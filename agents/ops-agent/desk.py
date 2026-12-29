"""The request desk: decides the next step from flows/*.yaml. No model and no web code here."""
import itertools
import re
import time
from pathlib import Path
from threading import Lock

import yaml

FLOWS = {f.stem: yaml.safe_load(f.read_text(encoding="utf-8"))
         for f in sorted(Path(__file__).with_name("flows").glob("*.yaml"))}
NUMBERS = itertools.count(1001)

desks = {}  # session id -> Desk. In memory: a restart clears conversations and requests.


def lower(text):
    return text.replace("İ", "i").replace("I", "ı").lower()


def slug(text):
    text = lower(text).translate(str.maketrans("çğıöşü", "cgiosu"))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def execute(job, values):
    """DEMO: nothing is changed. The real calls (GitHub, LiteLLM, ...) belong here."""
    return job["done"].format(**values), job.get("show", "").format(**values)


class Desk:
    """One conversation. Status of a job:

    ask -> open -> done, or waiting (for approval) -> done
    ask -> have (already exists) or skipped (not needed)
    """

    def __init__(self, flow, who=""):
        self.flow, self.who = flow, who
        self.rules = FLOWS[flow]
        self.jobs, self.bundles = self.rules["jobs"], self.rules["bundles"]
        self.all_fields = self.rules["fields"]
        self.wanted = []  # what the user asked for, in order
        self.status = {}
        self.fields = {}
        self.result = {}
        self.log = []
        self.tickets = {}  # job -> its latest request for approval
        self.news = []  # decisions the user has not seen yet
        self.lock = Lock()  # one message at a time
        self.answered = None, None  # last message id and its answer, for a repeated message

    # --- Reading the rules ---

    def needs(self, job):
        return self.jobs[job].get("needs", {})

    def needed_by(self, job):
        """An open job that cannot run without this one."""
        return next((j for j, s in self.status.items() if s == "open" and job in self.needs(j)), None)

    def needs_approval(self, job):
        rule = self.jobs[job].get("approval", False)
        if isinstance(rule, dict):
            return any(self.fields.get(f) == v for f, v in rule.items())
        return rule

    def critical(self, job):
        """A person should look at this one on its own."""
        return any(re.fullmatch(pattern, self.fields.get(f, ""))
                   for f, pattern in self.jobs[job].get("critical", {}).items())

    def checks(self, job):
        """What we know about the jobs that had to come first."""
        return [{"ok": self.status.get(need) == "done",
                 "text": f"{self.jobs[need]['title']}: " + ("burada yapıldı" if self.status.get(need) == "done"
                                                            else "kullanıcı “hazır” dedi, doğrulanmadı")}
                for need in self.needs(job)]

    def step(self):
        """The one thing to do now: (kind, job, field), or None."""
        for job in self.wanted:
            if found := self._visit(job):
                return found
        return None

    def _visit(self, job):
        status = self.status.setdefault(job, "ask")
        if status == "ask":
            return "ask", job, None
        if status != "open":
            return None
        for need in self.needs(job):
            if self.status.get(need) == "skipped":  # declined before, but required now
                self.status[need] = "ask"
            if found := self._visit(need):
                return found
        first = [*self.needs(job), *self.jobs[job].get("after", [])]
        if any(self.status.get(j) == "waiting" for j in first):
            return None
        for field in self.jobs[job].get("fields", []):
            if field not in self.fields:
                return "field", job, field
        return "confirm", job, None

    def plan(self):
        """Every job that is in play, in the order it will run."""
        order = []

        def add(job):
            if job in order:
                return
            if self.status.get(job, "ask") in ("open", "waiting", "done"):
                for need in self.needs(job):
                    add(need)
            order.append(job)

        for job in self.wanted:
            add(job)
        return order

    # --- Values ---

    def label(self, field, value):
        """How a value is shown: "dis" -> "İnternet"."""
        return self.all_fields[field].get("choices", {}).get(value, value)

    def values(self, job):
        return ", ".join(self.label(f, self.fields[f])
                         for f in self.jobs[job].get("fields", []) if f in self.fields)

    def clean(self, field, value):
        """The value in its final form, or None when it breaks the rule."""
        rule, value = self.all_fields[field], str(value).strip()
        if "choices" in rule:
            for key, label in rule["choices"].items():
                if slug(value) in (slug(key), slug(label)):
                    return key
            return None
        if rule.get("form") == "slug":
            value = slug(value)
        if rule.get("form") == "upper":
            value = value.upper()
        return value if re.fullmatch(rule["check"], value) else None

    # --- What the user can do. Each returns a line to show, or None ---

    def want(self, name):
        bundle = self.bundles.get(name)
        then = [] if bundle else [self.jobs[name].get("then")]
        for job in bundle["jobs"] if bundle else [name, *filter(None, then)]:
            if job not in self.wanted:
                self.wanted.append(job)
            if self.status.get(job) in (None, "skipped") or (self.status[job] == "ask" and not bundle):
                self.status[job] = "ask" if bundle and job in bundle["ask"] else "open"

    def set_field(self, field, value):
        new = self.clean(field, value)
        rule = self.all_fields[field]
        if new is None:
            hint = rule.get("hint") or "seçenekler: " + ", ".join(rule["choices"].values())
            return f"“{value}” olmadı ({hint})."
        if self.fields.get(field) == new:
            return None
        used = next((j for j in self.result if field in self.jobs[j].get("fields", [])), None)
        if used and field in self.fields:
            return f"{self.jobs[used]['title']} “{self.label(field, self.fields[field])}” ile işlendi, artık değiştiremem."
        self.fields[field] = new
        return f"Aldım: {self.label(field, new)}."

    def have(self, job):
        self.status[job] = "have"
        self.write(job, "zaten vardı")
        return f"Tamam, {self.jobs[job]['title']} hazır sayıyorum."

    def open(self, job):
        self.status[job] = "open"

    def skip(self, job):
        if parent := self.needed_by(job):
            return f"Bunu atlayamam, {self.jobs[parent]['title']} için şart. Zaten varsa “Zaten var” de."
        self.status[job] = "skipped"
        self.write(job, "ihtiyaç yok")
        return f"Tamam, {self.jobs[job]['title']} adımını geçiyorum."

    def run(self, job):
        if self.needs_approval(job):
            self.status[job] = "waiting"
            self.result[job] = "Onay bekliyor"
            no = f"T-{next(NUMBERS)}"
            self.tickets[job] = {"no": no, "since": time.time()}
            self.write(job, f"{no} onaya gönderildi")
            return f"⏳ {self.jobs[job]['title']} onay ekranına düştü, talep no **{no}**."
        return self.finish(job)

    def approve(self, job):
        no = self.tickets[job]["no"]
        self.write(job, f"{no} onaylandı")
        return f"👍 {no} onaylandı.\n{self.finish(job)}"

    def reject(self, job, reason):
        """Back to the user, who can fix the values and send it again."""
        no = self.tickets[job]["no"]
        self.status[job] = "open"
        del self.result[job]
        self.write(job, f"{no} reddedildi: {reason}")
        return f"❌ {no} reddedildi: {reason}\nDüzeltip tekrar gönderebilirsin."

    def finish(self, job):
        values = {f: self.label(f, v) for f, v in self.fields.items()}
        values |= {f"{f}_id": v for f, v in self.fields.items()}
        self.result[job], shown = execute(self.jobs[job], values)
        self.status[job] = "done"
        self.write(job, self.result[job])
        return f"✅ {self.result[job]}." + (f"\n```\n{shown}```" if shown else "")

    def write(self, job, text):
        self.log.append({"time": time.strftime("%H:%M:%S"), "job": self.jobs[job]["title"], "text": text})

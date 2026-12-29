"""The request desk: decides the next step from flows.yaml. No model and no web code here."""
import re
import time
from pathlib import Path

import yaml

RULES = yaml.safe_load(Path(__file__).with_name("flows.yaml").read_text(encoding="utf-8"))
FIELDS, JOBS, BUNDLES = RULES["fields"], RULES["jobs"], RULES["bundles"]


def execute(job, fields):
    """DEMO: nothing is changed. The real Bitbucket / ArgoCD calls belong here."""
    return JOBS[job]["done"].format(**{f: label(f, v) for f, v in fields.items()})


def label(field, value):
    """How a value is shown: "dis" -> "İnternet"."""
    return FIELDS[field].get("choices", {}).get(value, value)


def lower(text):
    return text.replace("İ", "i").replace("I", "ı").lower()


def slug(text):
    text = lower(text).translate(str.maketrans("çğıöşü", "cgiosu"))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def clean(field, value):
    """The value in its final form, or None when it breaks the rule."""
    rule, value = FIELDS[field], str(value).strip()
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


class Desk:
    """One developer's conversation. Status of a job:

    ask -> open -> done, or waiting (for approval) -> done
    ask -> have (already exists) or skipped (not needed)
    """

    def __init__(self):
        self.wanted = []  # what the developer asked for, in order
        self.status = {}
        self.fields = {}
        self.result = {}
        self.log = []

    # --- Reading the rules ---

    def needs(self, job):
        return JOBS[job].get("needs", {})

    def needed_by(self, job):
        """An open job that cannot run without this one."""
        return next((j for j, s in self.status.items() if s == "open" and job in self.needs(j)), None)

    def needs_approval(self, job):
        rule = JOBS[job].get("approval", False)
        if isinstance(rule, dict):
            return any(self.fields.get(f) == v for f, v in rule.items())
        return rule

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
        if any(self.status[need] == "waiting" for need in self.needs(job)):
            return None
        for field in JOBS[job].get("fields", []):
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

    # --- What the developer can do. Each returns a line to show, or None ---

    def want(self, name):
        bundle = BUNDLES.get(name)
        for job in bundle["jobs"] if bundle else [name]:
            if job not in self.wanted:
                self.wanted.append(job)
            if self.status.get(job) in (None, "skipped") or (self.status[job] == "ask" and not bundle):
                self.status[job] = "ask" if bundle and job in bundle["ask"] else "open"

    def set_field(self, field, value):
        new = clean(field, value)
        rule = FIELDS[field]
        if new is None:
            hint = rule.get("hint") or "seçenekler: " + ", ".join(rule["choices"].values())
            return f"“{value}” olmadı ({hint})."
        if self.fields.get(field) == new:
            return None
        used = next((j for j in self.result if field in JOBS[j].get("fields", [])), None)
        if used and field in self.fields:
            return f"{JOBS[used]['title']} “{label(field, self.fields[field])}” ile işlendi, artık değiştiremem."
        self.fields[field] = new
        return f"Aldım: {label(field, new)}."

    def have(self, job):
        self.status[job] = "have"
        self.write(job, "zaten vardı")
        return f"Tamam, {JOBS[job]['title']} hazır sayıyorum."

    def open(self, job):
        self.status[job] = "open"

    def skip(self, job):
        if parent := self.needed_by(job):
            return f"Bunu atlayamam, {JOBS[parent]['title']} için şart. Zaten varsa “Zaten var” de."
        self.status[job] = "skipped"
        self.write(job, "ihtiyaç yok")
        return f"Tamam, {JOBS[job]['title']} adımını geçiyorum."

    def run(self, job):
        if self.needs_approval(job):
            self.status[job] = "waiting"
            self.result[job] = "DevOps onayı bekliyor"
            self.write(job, "onaya gönderildi")
            return f"⏳ {JOBS[job]['title']} DevOps onayına gitti. Onaylanınca kendim devam edeceğim."
        return self.finish(job)

    def approve(self, job):
        if self.status.get(job) != "waiting":
            return None
        self.write(job, "DevOps onayladı")
        return self.finish(job)

    def finish(self, job):
        self.result[job] = execute(job, self.fields)
        self.status[job] = "done"
        self.write(job, self.result[job])
        return f"✅ {self.result[job]}."

    def write(self, job, text):
        self.log.append({"time": time.strftime("%H:%M:%S"), "job": JOBS[job]["title"], "text": text})

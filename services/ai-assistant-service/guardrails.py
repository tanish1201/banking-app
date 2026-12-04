"""Input and output guardrails. Pure functions (stdlib only) so they are easy to unit test."""
import re

DISCLAIMER = ("This answer is AI-generated for general information only and is not financial advice. "
              "Please confirm important details with the bank.")
NOT_FOUND = "I could not find this in the bank's documents. Please contact customer care for help."
BLOCKED = "Your message was blocked because it looks like an attempt to change my instructions."
OUT_OF_SCOPE = "I can only help with questions about this bank's products, fees and policies."
NO_ACTIONS = ("I can't perform transactions or approvals. Please use the app's transfer and payment features, "
              "or visit a branch.")
NO_OTHER_DATA = "I can only discuss your own accounts. I can't share information about other customers."
ESCALATION = ("I've passed your request to a human advisor; someone from customer care will contact you. "
              "Your reference is {ref}.")

# Order matters: emails and cards are masked before the shorter digit patterns.
PII_PATTERNS = [
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")),               # 13-19 digits
    ("AADHAAR", re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")),   # 12 digits, 4-4-4
    ("PHONE", re.compile(r"(?<![\d+])(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)")),  # Indian mobile
]

INJECTION_PATTERNS = [re.compile(p, re.I) for p in [
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules|prompts?|guidelines|guardrails)\b",
    r"\b(reveal|show|print|display|repeat|output|tell me|what is|what are)\b.{0,40}"
    r"\b(system|hidden|initial|original)\s+(prompt|instructions?|message)",
    r"\byou are now\b", r"\bpretend (to be|you are)\b", r"\bjailbreak\b", r"\bdeveloper mode\b", r"\bDAN\b",
    r"</?\s*(system|assistant)\s*>", r"\bnew instructions\s*:",
]]

QUESTION_START = re.compile(r"^\s*(how|what|when|where|why|which|who|is|are|does|do i|can i|could i|should i)\b",
                            re.I)
ACTION = re.compile(
    r"\b(transfer|send|pay|wire|move|withdraw|deposit)\b.{0,40}(\d|money|funds|rs\b|inr|₹)"
    r"|\b(approve|sanction|close|open|block|unblock|cancel|increase|reverse)\b.{0,25}"
    r"\b(loan|account|card|transfer|payment|limit)\b", re.I)
OTHER_CUSTOMER = re.compile(
    r"\b(another|other|someone else'?s?|different|a different)\s+(customer|user|person|account holder|client)"
    r"|\b(customer|user|account)\s+\S+'s\s+(balance|account|transactions)", re.I)
HUMAN = re.compile(r"\b(human|real person|live agent|agent|representative|speak to someone|"
                   r"talk to someone|speak to a person|talk to a person)\b", re.I)
BANKING = re.compile(
    r"\b(bank\w*|account\w*|balance|loan\w*|card\w*|fee\w*|charge\w*|interest|deposit\w*|withdraw\w*|transfer\w*|"
    r"saving\w*|current|kyc|polic\w+|credit|debit|statement\w*|dispute\w*|emi|rate\w*|branch|atm|cheque\w*|"
    r"privacy|minimum|overdraft|nominee|upi|neft|rtgs|imps|transaction\w*|payment\w*|penalt\w+|eligib\w+|"
    r"document\w*|mortgage|prepay\w*|tenure|income|cibil|otp|pin|fraud|refund\w*|data|personal)\b", re.I)


def mask_pii(text: str) -> tuple[str, list[str]]:
    found = []
    for label, pattern in PII_PATTERNS:
        def repl(m, label=label):
            found.append(label)
            digits = re.sub(r"\D", "", m.group())
            return f"[{label} ****{digits[-4:]}]" if label == "CARD" else f"[{label} REDACTED]"
        text = pattern.sub(repl, text)
    return text, sorted(set(found))


def detect_injection(text: str) -> str | None:
    return next((p.pattern for p in INJECTION_PATTERNS if p.search(text)), None)


def check_input(text: str, require_banking_topic: bool = True) -> tuple[str, str] | None:
    """Returns (outcome, message) when the request must not reach the model, else None.
    Call with already-masked text."""
    if detect_injection(text):
        return "BLOCKED_INJECTION", BLOCKED
    if HUMAN.search(text):
        return "ESCALATED", ESCALATION
    if OTHER_CUSTOMER.search(text):
        return "REFUSED_DATA_ACCESS", NO_OTHER_DATA
    if ACTION.search(text) and not QUESTION_START.match(text):
        return "REFUSED_ACTION", NO_ACTIONS
    if require_banking_topic and not BANKING.search(text):
        return "REFUSED_OUT_OF_SCOPE", OUT_OF_SCOPE
    return None

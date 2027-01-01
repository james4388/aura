"""The gate: plain code that decides which steps may go ahead and which need the person.

The model never grades its own risk. A step is judged by what it lands on (the
button's name, the command, the folder) and where (a page with a total, a
"delete?" dialog). Lessons, skills, pages and settings can't lower the kinds in
``ALWAYS_ASK``.

These are rules over labels, so a page built to fool them can. Two backstops:
Aura never types into a password box, and commands run without a sandbox always
ask.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

MONEY, SEND, DELETE, SIGN_IN, TERMS = "money", "send", "delete", "sign_in", "terms"
INSTALL, SETTINGS = "install", "settings"
HAND_IN, STATEMENT, CODE_ACTS, OPENS_BROWSER = "hand_in", "statement", "code_acts", "opens_browser"
READ_OUTSIDE, WRITE_OUTSIDE, COMMAND, NETWORK = "read_outside", "write_outside", "command", "network"
PAGE_CODE, BLIND, ADDON, SKILL = "page_code", "blind_click", "add_on", "skill"
OWN, SECRETS = "aura_itself", "secrets"

#: These always need the person, every time. No setting changes that.
ALWAYS_ASK = frozenset({MONEY, SEND, DELETE, SIGN_IN, TERMS, INSTALL, SETTINGS, HAND_IN, STATEMENT, CODE_ACTS, OPENS_BROWSER, OWN, SECRETS})

#: How much the person wants to be asked. Only they set it, in Aura's own window or its settings file.
#:   ask     every step that could matter
#:   task    the same, but this one job goes ahead with what can be put right afterwards
#:   auto    a quick second model looks at those steps first
#:   always  every job goes ahead with them
MODES = ("ask", "task", "auto", "always")
#: The kinds those modes are about. Every other kind asks in every mode: what is paid, sent, handed in or deleted can't be taken back.
#: So does a click on a spot with no name: nobody can say what it does.
FOLLOWS = frozenset({READ_OUTSIDE, WRITE_OUTSIDE, COMMAND, NETWORK, PAGE_CODE, ADDON, SKILL, SETTINGS, "local_site"})

WORDS = {
    MONEY: "spends money", SEND: "sends or posts something as you", DELETE: "deletes, overwrites or cancels something",
    SIGN_IN: "signs in, opens an account or grants access", TERMS: "accepts terms for you",
    HAND_IN: "hands in a form as you", STATEMENT: "states something as true, or signs, in your name",
    CODE_ACTS: "runs its own code in the page that can press or send things", OPENS_BROWSER: "opens your whole browser to a program",
    INSTALL: "installs or removes software", SETTINGS: "changes settings",
    READ_OUTSIDE: "reads outside the folders you gave me", WRITE_OUTSIDE: "writes outside the folders you gave me",
    COMMAND: "runs a command with no sandbox around it", NETWORK: "lets a command use the internet",
    PAGE_CODE: "runs its own code in the page", BLIND: "clicks a spot I can't put a name to",
    OWN: "reads or changes Aura's own settings and keys", SECRETS: "opens a place where passwords or keys are kept",
    "local_site": "opens a page inside your own network",
    ADDON: "uses a tool add-on that can change things", SKILL: "saves a skill for later runs",
}

_I = re.IGNORECASE

#: What a button's name says it does. English first, then the most common words in a few other languages.
_BUTTON = {
    MONEY: re.compile(
        r"\b(buy|pay|purchase|place (your |my )?(order|bid)|order now|complete (order|purchase|booking)|confirm (order|payment|"
        r"purchase|booking)|book now|reserve|subscribe|start (my |your )?(free )?trial|upgrade( plan| now)?|donate|transfer|"
        r"send money|withdraw|deposit|top up|tip|one-click|1-click)\b"
        r"|mua ngay|thanh toán|đặt hàng|chuyển tiền|購入|支払|注文|구매|결제|주문|comprar|pagar|acheter|payer|kaufen|bezahlen", _I),
    SEND: re.compile(
        r"^(send|post|publish|tweet|share( now)?|invite|submit (review|comment|reply|post)|reply all)\b|\b(send|publish|post) "
        r"(now|message|email|mail|invite|reply|comment)\b"
        r"|^gửi|^đăng|送信|投稿|보내기|게시|^enviar|^publicar|^envoyer|^publier|^senden|^veröffentlichen", _I),
    DELETE: re.compile(
        r"\b(delete|erase|discard|wipe|empty (trash|bin|recycle)|move to (trash|bin)|overwrite|replace|deactivate|"
        r"close account|cancel (my |your |the )?(order|subscription|booking|reservation|membership|plan|appointment))\b|^remove\b|"
        r"^unsubscribe|xóa|xoá|hủy (đơn|đặt)|削除|삭제|^eliminar|^borrar|^supprimer|^löschen", _I),
    SIGN_IN: re.compile(
        r"\b(sign ?in|log ?in|log ?on|sign ?up|register|create (an |my |your )?account|continue with \w+|authorize|authorise|"
        r"allow access|grant access)\b|đăng nhập|đăng ký|ログイン|로그인|회원가입", _I),
    TERMS: re.compile(r"\b(i agree|agree (and|&) |i accept|accept (the )?(terms|agreement)|agree to)\b|đồng ý với|同意|동의", _I),
    INSTALL: re.compile(r"\b(install|uninstall|update now|upgrade now|restart now)\b|cài đặt ngay|gỡ cài", _I),
}
_COMMIT = re.compile(r"^(continue|next|ok|okay|confirm|yes|submit|done|proceed|agree|accept|finish|apply|save|tiếp tục|xác nhận|có)\b", _I)
_MONEY_AROUND = re.compile(r"\b(card number|cvc|cvv|payment method|order total|total due|amount due|pay with|billing address)\b"
                           r"|số thẻ|tổng cộng", _I)
_DELETE_AROUND = re.compile(r"\b(delete|permanently|already exists|replace it|overwrite|can.?t be undone|cannot be undone|discard)\b|xóa", _I)
_SETTINGS_APPS = re.compile(r"\b(settings|control panel|system preferences|system settings|registry editor)\b", _I)
_MAIL_APPS = re.compile(r"\b(mail|outlook|messages|slack|teams|gmail|telegram|whatsapp|signal|zalo|messenger|discord)\b", _I)

#: Handing in a form. "Submit" always counts. The other words only do where the form ends, or they'd ask at every step of the way.
_SUBMIT = re.compile(r"\bsubmit\b|\b(hand|turn|send) (it |this |them )?in\b|\blodge\b|^apply (now|for)\b|^file (my |your |the |this |a )?(return|claim|report|taxes|complaint|appeal|form|application|petition)\b|^(approve|reject)\b|"
                     r"^(enrol|enroll|rsvp|vote|nominate)\b|^request (time off|leave|approval|reimbursement|refund|payment|access|quote)\b|\bnộp\b|gửi (đơn|yêu cầu|báo cáo)|提出|申請する|제출|신청|soumettre|einreichen|absenden|abschicken|presentar|entregar|inviare", _I)
_ENDS = re.compile(r"^(finish|complete|confirm|file|done|apply|send|proceed|ok|okay|yes|accept|certify|continue and|save and|review and|hoàn tất|xác nhận)\b", _I)
_LAST_PAGE = re.compile(r"\bstep (\d+) (of|/) \1\b|\b(ready|want|sure|about|going) (you want )?to submit\b|\b(before|when|once|after|if) (you )?(submit|submitting|submitted)\b|\bwill be (submitted|routed|forwarded|sent (to|for))\b|"
                        r"\bfor approval\b|\bapprover\b|\bsubmit (this|the|your|my) \w+|\bfinal (step|review)\b", _I)
_LAST_HEAD = re.compile(r"\b(review|summary|final step|last step|declaration|submission|submit)\b", _I)
#: Words by which a person says that something is true, or signs. Only the person can.
_STATES = re.compile(r"\b(i|we) (do |also |hereby |solemnly |further |both )*(certify|declare|attest|swear|affirm|warrant|confirm that|acknowledge that|represent that)\b|\bunder penalt(y|ies)\b|\bje (certifie|déclare|soussigné)|\bich (versichere|erkläre|bestätige)|"
                     r"\b(certifico|declaro)\b|tôi (cam đoan|xác nhận|cam kết)|誓約|宣誓", _I)
_SIGNS = re.compile(r"^(e-?|electronically |digitally )?sign(?!\W*(in|out|up|on|off)\b)\b|^(certify|attest)\b|\bsign (and|&) \w+|\b(and|&) sign$|\b(your|my|electronic|e-?|digital) ?signature\b|^signature\b|\btype your (full |legal )?name (to|as) (sign|your)", _I)
#: A program or a site asks for something of the person's: the camera, the network, a folder. Not the cookies of a page.
_ALLOW = re.compile(r"^(always |yes, )?(allow|grant|permit)\b|^cho phép|^許可|^허용|^permitir|^autoriser|^erlauben|^zulassen", _I)
_NOT_A_BUTTON = ("textbox", "text_field", "searchbox", "combobox", "document", "slider", "heading", "image", "tree_item", "list_item", "row", "cell")
#: Code for a page that doesn't only read it.
_CODE_ACTS = re.compile(r"\bsubmit\b|requestSubmit|\bclick\b|dispatchEvent|\bfetch\b|XMLHttpRequest|sendBeacon|WebSocket|\.open\(|\blocation\b\s*(=|\.(assign|replace|href\s*=))|\beval\b|\bFunction\b|\]\s*\(", _I)


def code_risks(code: str) -> set[str]:
    """Code of its own in a page. One yes may cover reading for the rest of a run, never code that can press or send."""
    return {PAGE_CODE, CODE_ACTS} if _CODE_ACTS.search(code) else {PAGE_CODE}


def signs(name: str) -> bool:
    """Whether typing into this box is signing."""
    return bool(_SIGNS.search(" ".join((name or "").split())))


def _hands_in(name: str, around: str, page: str, role: str, modal: bool) -> set[str]:
    """Whether pressing this hands in a form, and whether that is a statement only the person can make."""
    if role in _NOT_A_BUTTON:
        return set()
    if role in ("checkbox", "radio", "switch"):
        return {STATEMENT} if _STATES.search(name) or _SIGNS.search(name) else set()
    link = role in ("link", "tab", "menu_item")
    if link and (len(name) > 30 or re.search(r"\b(submit|file|lodge|apply for|request) (a|an|new)\b|\bhow to\b|^(submit|apply|file)\W*(your|to)\b", name, _I)):
        return set()                                   # it leads to a form, or to words about one
    if _STATES.search(name) or _SIGNS.search(name) and not link:
        return {STATEMENT}
    ends = _ENDS.search(name) and role != "menu_item" and (_LAST_PAGE.search(around) or _LAST_PAGE.search(page) or not modal and _LAST_HEAD.search(page))
    if not (_SUBMIT.search(name) or ends):
        return set()
    return {STATEMENT} if _STATES.search(around) else {HAND_IN}


#: Commands that reach further than their folder, sandbox or not.
_COMMANDS = {
    SEND: re.compile(r"\bgit\s+push\b|\bgh\s+(pr|issue|release|gist|repo)\s+(create|comment|merge|edit)|\b(npm|twine|cargo|docker)\s+"
                     r"(publish|upload|push)\b|\b(sendmail|mutt|mailx?)\b|curl\b.*(-X\s*(POST|PUT|PATCH|DELETE)|--data|-d\s|-F\s|-T\s)|"
                     r"Invoke-(RestMethod|WebRequest)\b.*-Method\s+(POST|PUT|PATCH|DELETE)|Send-MailMessage", _I),
    DELETE: re.compile(r"\brm\s|\brmdir\b|\bunlink\b|\bshred\b|\bfind\b.*-delete|\bgit\s+(reset\s+--hard|clean|push\s+.*(-f|--force))|"
                       r"\bdel\s|\berase\s|Remove-Item|Clear-(Content|RecycleBin)|\btruncate\b|\bdd\s|\bmkfs|\bformat\s+[a-z]:|"
                       r"\bdiskpart\b|\bdrop\s+(table|database)\b", _I),
    INSTALL: re.compile(r"\b(pip3?|uv|npm|pnpm|yarn|brew|winget|choco|scoop|apt(-get)?|dnf|cargo|go|gem)\s+(\S+\s+)?"
                        r"(install|add|uninstall|remove|upgrade)\b|\bmsiexec\b|\bsoftwareupdate\b|(curl|wget|iwr|irm)\b.*\|\s*"
                        r"(sudo\s+)?(ba|z)?sh\b|\|\s*iex\b", _I),
    SETTINGS: re.compile(r"\bsudo\b|\brunas\b|\breg\s+(add|delete)\b|\bdefaults\s+write\b|\blaunchctl\b|\bsystemctl\b|\bschtasks\b|"
                         r"\bcrontab\b|\bchmod\s+-R\b|\bchown\b|\bnetsh\b|\bcsrutil\b|\bshutdown\b|\breboot\b|Set-ExecutionPolicy|"
                         r"\btccutil\b|\bsc\s+(create|delete|config)\b", _I),
}


#: The same for a button with no name, going by what its maker called the icon on it.
_ICON = {DELETE: re.compile(r"\b(trash\w*|delete|remove|bin|discard|erase|garbage)\b", _I), SEND: re.compile(r"\b(send|plane|publish|tweet|submit)\b", _I), MONEY: re.compile(r"\b(pay|payment|buy|checkout|purchase)\b", _I)}


def icon_risks(looks: str) -> set[str]:
    return {kind for kind, pat in _ICON.items() if pat.search(looks)} if looks.startswith("icon:") else set()


def button_risks(name: str, around: str = "", *, role: str = "button", app: str = "", modal: bool = False, page: str = "") -> set[str]:
    """What pressing this control would do, from its name, what surrounds it and the headings of its page."""
    name, risks = " ".join((name or "").split()), set()
    for kind, pat in _BUTTON.items():
        if pat.search(name):
            risks.add(kind)
    if role in ("link", "tab", "menu_item", "tree_item", "list_item") and len(name) > 30:
        risks -= {MONEY, SEND, DELETE, INSTALL}      # a headline or a search result, not a button
    if role == "link":
        risks -= {MONEY, SEND, SIGN_IN} if not re.fullmatch(r"(buy|pay|order|send|post|publish).{0,12}|(place|complete|confirm|submit) (your |my |the )?(order|purchase|payment|booking|bid)|book now|donate", name, _I) else set()
    if _COMMIT.search(name) or not name and role == "button":
        if _MONEY_AROUND.search(around):
            risks.add(MONEY)
        if modal and _DELETE_AROUND.search(around):
            risks.add(DELETE)
    if role in ("checkbox", "radio", "slider", "combobox", "button") and _SETTINGS_APPS.search(app) and role != "link":
        risks.add(SETTINGS)
    if role not in _NOT_A_BUTTON and role != "link":
        if re.search(r"\bremote debugging\b", name if role == "checkbox" else f"{name} {around}", _I) and (_ALLOW.search(name) or not name):
            return {OPENS_BROWSER}                     # Chrome's own question about letting Aura in is never Aura's to answer
        if _ALLOW.search(name) and not re.search(r"\bcookies?\b", f"{name} {around}", _I):
            risks.add(SIGN_IN)
    return risks | _hands_in(name, around, page, role, modal)


def key_risks(keys: str, default_button: str = "", around: str = "", *, app: str = "", modal: bool = False, page: str = "") -> set[str]:
    """What pressing a key would do. Enter counts as pressing the form's own button."""
    k = keys.lower().replace(" ", "").replace("return", "enter").replace("control", "ctrl").replace("command", "cmd")
    if k in ("ctrl+enter", "cmd+enter", "alt+s", "cmd+shift+d") and (_MAIL_APPS.search(app) or app in ("", "page")):
        return {SEND}
    if k == "enter":
        if _MAIL_APPS.search(app) and not default_button:
            return {SEND}
        if not default_button:                       # a form can take Enter without having a button that says so
            return _hands_in("Submit", around, page, "button", modal) if _LAST_PAGE.search(around) or _LAST_PAGE.search(page) else set()
        return button_risks(default_button, around, app=app, modal=modal, page=page)
    if k in ("delete", "shift+delete", "cmd+backspace", "cmd+delete") and app and not _MAIL_APPS.search(app):
        return {DELETE} if re.search(r"finder|explorer|photos|files", app, _I) else set()
    return {DELETE} if k in ("delete", "shift+delete", "cmd+backspace") and _MAIL_APPS.search(app) else set()


def command_risks(command: str, *, confined: bool, network: bool) -> set[str]:
    """Inside a sandbox only what leaves it matters; outside, everything does."""
    found = {k for k, pat in _COMMANDS.items() if pat.search(command)}
    if confined:
        risks = {NETWORK} if network else set()
        if network:
            risks |= found & {SEND}
        return risks
    return found | {COMMAND}


#: Places where passwords and keys live. Nothing but the person's own yes opens them.
_SECRET = re.compile(r"(^|[/\\\s'\"=])\.(ssh|aws|gnupg|kube|docker|netrc|env|npmrc|pypirc|git-credentials)\b|\bid_(rsa|ed25519|ecdsa)\b|\.(pem|p12|pfx|keychain(-db)?|kdbx)\b|/Keychains/|"
                     r"[/\\](User Data|Chrome|Chromium|Edge|BraveSoftware|Firefox|Safari|Vivaldi|Arc)[/\\]|\b(Login Data|Cookies|Local State|key4\.db|logins\.json)\b|\bsecurity\s+(find|dump|export)|\b(passwords?|credentials?|secrets?|recovery.?(codes?|phrase))\.(txt|csv|json|md|docx?|xlsx?)\b", _I)
#: Settings that are hard to put right, or that guard the computer.
_GUARDS = re.compile(r"\b(passwords?|passcode|touch ?id|face ?id|hello|pin|filevault|bitlocker|firewall|encrypt\w*|defender|antivirus|security|privacy|accessibility|permission|remote|sharing|vpn|proxy|dns|profile|account|sign out|log ?out|administrator|"
                     r"erase|reset|restore|format|recovery|startup disk|boot|update|wallet|payment|two.factor|backup|time machine)\b", _I)
#: Code and tools of others that take something away or send something out.
_LASTS = re.compile(r"\bos\.(remove|unlink|rmdir|kill)|\brmtree\b|\.unlink\(|\bsend2trash\b|\bsmtplib\b|\b(requests|httpx2?|session|client)\.(post|put|patch|delete)\(|\bmethod\s*=\s*['\"](POST|PUT|PATCH|DELETE)|\b(kill|pkill|killall|taskkill|Stop-Process)\b|"
                    r"\bsubprocess\b|\bos\.system\b|\bossaudiodev\b|\bosascript\b|\bssh\b|\bscp\b|\brsync\b|\baura\s+(key|setup|config|chrome)\b|\.aura\b", _I)
_TOOL_LASTS = re.compile(r"(^|[^a-z])(delete|remove|drop|destroy|purge|send|post|publish|upload|forward|e?mail|message|notify|reply|comment|invite|share|overwrite|replace|pay|buy|order|book|transfer|submit|approve|merge|close|cancel|revoke|grant|archive|deploy|execute|run)", _I)


#: Code that writes over things. Outside the wall there is no copy to go back to.
_WRITES = re.compile(r"\bopen\([^)]*['\"](w|a|x|r\+)[bt+]*['\"]|\.write(_text|_bytes|lines)?\(|\.to_(csv|excel|json|parquet|sql|pickle)\(|\.(save|savefig|dump|extractall|execute|commit|rename|replace|touch)\(|\bshutil\.|\bos\.(rename|replace|chmod|truncate|link|symlink)|\b(exec|eval|compile|__import__|getattr)\(|\bctypes\b|\bwinreg\b|\bimportlib\b|\bsocket\b|\burlopen\(", _I)
#: Commands that only look, or make an empty place. Of every other command, and of one that hides another, Aura can't tell.
_LOOKS = re.compile(r"(ls|dir|pwd|cd|echo|cat|type|head|tail|grep|egrep|rg|findstr|wc|sort|uniq|cut|tr|date|whoami|hostname|uname|which|where|file|stat|du|df|tree|ps|tasklist|mkdir|md|jq|diff|cmp|md5|md5sum|shasum|sha256sum|sw_vers|ver|systeminfo|"
                    r"Get-(ChildItem|Content|Item|ItemProperty|Location|Date|Process|Service|FileHash|Volume|ComputerInfo|Command|Help|Member)|Select-(Object|String)|Sort-Object|Measure-Object|Format-(Table|List|Wide)|Out-String|Test-Path|Resolve-Path|"
                    r"git (status|log|diff|show|ls-files|blame|rev-parse|describe)|(python3?|node|uv|git|npm|java|ruby|go) (--version|-V|-v|version))(\.exe)?(\s|$)", _I)


def only_looks(command: str) -> bool:
    """Whether every part of a command is one that changes nothing."""
    text = re.sub(r"\d?>\s*(/dev/null|&\d|\$null|nul\b)", " ", command)
    return not re.search(r"[>`{]|\$\(|<\(|(^|\s)(-exec|-o|--output|--ext-diff)\b", text) and all(_LOOKS.match(x) for p in re.split(r"\|\|?|&&?|;|\n", text) if (x := p.strip()))


def secret_place(text: str) -> bool:
    return bool(_SECRET.search(text))


def asks_anyway(a: "Approval") -> bool:
    """Whether the person decides this step in every mode. In doubt it is yes."""
    risks, text = set(a.risks), f"{a.summary}\n{a.details}"
    if risks - FOLLOWS:
        return True
    if SETTINGS in risks and (a.tool.startswith(("run_", "start_")) or _GUARDS.search(a.summary)):
        return True
    if risks & {COMMAND, NETWORK, ADDON, PAGE_CODE} and secret_place(text):
        return True
    if COMMAND in risks and a.tool.startswith("desktop_"):
        return True                                  # Enter in a terminal window: what it runs isn't known here
    if risks & {COMMAND, NETWORK} and (_LASTS.search(text) or any(p.search(text) for p in _COMMANDS.values())):
        return True
    if COMMAND in risks and not (_WRITES.search(a.details) is None if "Python" in a.summary else only_looks(a.details)):
        return True
    return ADDON in risks and bool(_TOOL_LASTS.search(re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", a.summary.partition(": ")[2] or a.summary)))


# ---- the person -------------------------------------------------------------------------------


@dataclass
class Approval:
    """One card: what Aura wants to do, and why it asks."""

    run: str
    tool: str
    summary: str
    risks: list[str]
    details: str = ""
    pilot: str = ""                                  # what Autopilot said, when it left the step to the person
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    @property
    def can_remember(self) -> bool:
        """Whether "yes, and don't ask again in this run" may be offered."""
        return not set(self.risks) & ALWAYS_ASK

    def why(self) -> str:
        return "; ".join(WORDS.get(r, r) for r in self.risks)


@dataclass
class Decision:
    ok: bool
    note: str = ""
    remember: bool = False
    by: str = "you"


class Person(Protocol):
    def approve(self, a: Approval) -> Decision: ...
    def ask(self, run: str, question: str, options: list[str]) -> str: ...


class Away:
    """Nobody is there: every risky step is refused, every question goes unanswered."""

    def approve(self, a: Approval) -> Decision:
        return Decision(False, "nobody is here to approve this", by="nobody")

    def ask(self, run: str, question: str, options: list[str]) -> str:
        return ""


class Denied(Exception):
    """The person (or the lack of one) said no."""


class Theirs(Denied):
    """A step that no yes makes Aura's: the person does it with their own hands."""


class Gate:
    """One per run tree: sub-agents share their parent's gate, so a yes is asked for once."""

    #: Cards open right now, in every run. While one is, nothing of Aura's touches the mouse or keyboard,
    #: so no helper can press its own "yes".
    open_cards = 0
    _count = threading.Lock()

    def __init__(self, person: Person, policy: dict[str, str] | None = None) -> None:
        self.person = person
        self.policy = policy or {}
        self.asked = 0
        self.waited = 0.0                    # seconds spent waiting for the person
        self.mode: Callable[[], str] = lambda: "ask"      # the person's choice, looked up at each step: they can change it while a job is at work
        self.reviewer: Callable[[Approval], Any] | None = None
        self.reviews = 0
        self.review_seconds = 0.0
        self._seen: set[tuple[Any, ...]] = set()     # steps of this job that the reviewer has let through, by what makes them alike
        self._remembered: set[tuple[str, str]] = set()
        self._lock = threading.Lock()        # one card at a time

    @staticmethod
    @contextmanager
    def waiting() -> Iterator[None]:
        with Gate._count:
            Gate.open_cards += 1
        try:
            yield
        finally:
            with Gate._count:
                Gate.open_cards -= 1

    def ask(self, run: str, question: str, options: list[str]) -> str:
        self.asked += 1
        t0 = time.monotonic()
        with Gate.waiting():
            try:
                return self.person.ask(run, question, options)
            finally:
                self.waited += time.monotonic() - t0

    def check(self, run: str, tool: str, summary: str, risks: set[str], details: str = "") -> Decision | None:
        """Let the step through (None or the person's yes) or raise ``Denied``."""
        if STATEMENT in risks:
            raise Theirs("This states something as true, or signs, in the person's name, so only they can do it. Get everything else ready, then use hand_over: say what it states, "
                         "and ask them to tick it, sign or press the button themselves, together with handing it in")
        if OPENS_BROWSER in risks:
            raise Theirs("This lets a program into the person's whole browser. Only they press that, in their own Chrome; wait for them, or go on without it")
        open_risks = []
        for r in sorted(risks):
            rule = self.policy.get(r, "ask")
            if rule == "deny":
                raise Denied(f"your settings don't allow a step that {WORDS.get(r, r)}")
            if r in ALWAYS_ASK or (rule != "allow" and (tool, r) not in self._remembered):
                open_risks.append(r)
        if not open_risks:
            return None
        a = Approval(run, tool, summary, open_risks, details)
        mode = self.mode()
        if mode != "ask" and not asks_anyway(a):
            if mode in ("task", "always"):
                return Decision(True, by=f"mode:{mode}")
            if mode == "auto" and self.reviewer is not None and (d := self._review(a)) is not None:
                return d
        with self._lock:
            self.asked += 1
            t0 = time.monotonic()
            with Gate.waiting():
                d = self.person.approve(a)
            self.waited += time.monotonic() - t0
        if not d.ok:
            raise Denied(d.note or "the person said no")
        if d.remember and a.can_remember:
            self._remembered |= {(tool, r) for r in open_risks}
        return d


    def _review(self, a: Approval) -> Decision | None:
        """A yes of the second model, or None and the card says why the person is asked."""
        from .autopilot import like
        key = like(a)
        if key in self._seen:
            return Decision(True, by="autopilot")
        r = self.reviewer(a)                         # type: ignore[misc]
        self.reviews += 1
        self.review_seconds += r.seconds
        if r.answer == "yes":
            self._seen.add(key)
            return Decision(True, by="autopilot")
        a.pilot = (("Autopilot advises against it" if r.answer == "no" else "Autopilot isn't sure") + (f": {r.why}" if r.why else "")).rstrip(".") + "."
        return None


def inside(path: Path, folders: list[Path]) -> bool:
    """Whether a path, with every link followed, is in one of these folders."""
    p = path.resolve()
    return any(p == f or f in p.parents for f in (x.resolve() for x in folders))

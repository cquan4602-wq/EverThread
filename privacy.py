"""Local, stateless guards. Do not cache, print or store matched values."""
import json
import re
import unicodedata

# 明确说“这一轮别记/不保存”：整轮跳过，既不召回也不写入（和以前一样）；
# 排除“不要记录日志”“不保存明文/密码”等描述系统设计的正常开发句式。
_NOT_CLAUSE = r"[^，,。；;！？!?\n]{0,8}"
_OPTOUT_PATTERN = (
    r"(?<![特分识类级区性差个告])别记(?!{gap}(?:日志|耗时|指标|流水|审计))"
    r"|不要记录(?!{gap}(?:日志|耗时|指标|流水|审计|明文))"
    r"|不要记(?!录)(?!{gap}(?:日志|耗时|指标|流水|审计))"
    r"|不记录(?!{gap}(?:日志|耗时|指标|流水|审计|明文))"
    r"|不保存(?!明文|密码|私钥|密钥|口令|令牌|凭据|敏感|日志|副本|原图|原文件|用户|数据|到库|到数据库|进数据库|在前端|在本地|在客户端)"
    r"|隐私模式|off the record|do not (?:remember|save)"
).replace("{gap}", _NOT_CLAUSE)
OPTOUT = re.compile(
    _OPTOUT_PATTERN,
    re.I,
)

# 只是提到“密码、token、API key、验证码”是在正常聊开发；只有出现真实凭据样子的值
# 才当作敏感内容：常见 token 前缀 / PEM 头、数据库连接串口令、Authorization/Bearer 后的凭据值、
# 或“关键词 + 是/为/:/=/改成/设为/换成…”后紧跟的凭据样字符串。
_CRED_SEG = r"[A-Za-z0-9!@#$%^&*_.+\-/]"
_CRED_VALUE = (
    r"[A-Za-z0-9](?:" + _CRED_SEG + r"{2,}|"
    + _CRED_SEG + r"*\(" + _CRED_SEG + r"+\)" + _CRED_SEG + r"+)"
)
_CRED_END = r"(?![A-Za-z0-9_(\[\{.])"   # 后面紧跟 ( [ { . 时是代码/调用，不是凭据
_OPEN_QUOTE = r"[\"'“‘`]?"
_NOT_PLAIN_WORD = (
    r"(?!(?:empty|null|none|missing|required|invalid|expired|wrong|correct|optional|hidden|masked|"
    r"shown|visible|undefined|true|false|set|unset|changed|updated|reset|forgotten|here|this|that|"
    r"there|not|your|my|any|all|every|some|more|less|long|short|strong|weak|valid|enabled|disabled|"
    r"str|int|float|bool|bytes|string|number|boolean|object|array|dict|list|void|any|unknown|never|"
    r"minimum|maximum|min|max|type|types|value|values|field|fields|param|params|variable|function|"
    r"method|class|interface|request|response|hash|hashed|encrypt|encrypted|decrypt|decrypted|"
    r"salted|plaintext|plain|blank|default|placeholder|example|sample|dummy|mock|fake|old|new|"
    r"revoked|rotated|refreshed|issued|leaked|exposed|hardcoded|readonly|nullable|stored|saved|"
    r"sent|received|needed|used|matched|mismatch|denied|failed|error|jwt|oauth|bearer|cookie|"
    r"header|session|bcrypt|argon2|pbkdf2|scrypt|sha-?\d+|md5|aes|rsa|hmac|uuid|hex|base64|ocr|svg|"
    r"png|jpg|gif|regex|refresh|rotate|env|config|cfg|auto|manual|local|remote|authentication|"
    r"authorization|scheme|flow|mechanism|credential|credentials|standard|approach|pattern|support|"
    r"supported|documentation|docs|spec|specification|rfc|mode)"
    r"(?=$|[\s,，。;；!?！？|:\"'”’\)\]\}）】》>]|\.(?=$|[\s,，。;；!?！？])))"
)
_ASSIGN = r"(?:[:=：]|is\b|改成了|改成|改为|设成|设为|设置为|换成|换为|重置为|是|为)"
_CRED_KEYWORD = (
    r"(?<![A-Za-z0-9])(?:password|passwd|passcode|pwd|secret|token|api[ _-]?key|access[ _-]?token|"
    r"refresh[ _-]?token|secret[ _-]?key|client[ _-]?secret|npm[ _-]?token)"
)
_CN_CRED_KEYWORD = r"(?:密码|口令|私钥|验证码|密钥|秘钥|令牌)"
_DB_URI = (
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql|oracle)"
    r"://[^:/\s@]*:(?!(?:password|pass|pwd|secret|<[^>]*>|\$\{[^}]*\}|\.\.\.|xxx+|\*{3,})@)"
    r"[^@\s]{3,}@[^\s]+"
)
SECRET = re.compile(
    r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{12,}"
    r"|(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"
    r"|(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{10,}"
    r"|(?<![A-Za-z0-9])glpat-[A-Za-z0-9_-]{20,}"
    r"|(?<![A-Za-z0-9])hf_[A-Za-z0-9]{20,}"
    r"|(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"
    r"|(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])"
    r"|-----BEGIN"
    r"|" + _DB_URI +
    r"|authorization\s*[:=]\s*(?:basic|bearer|token)\s+" + _NOT_PLAIN_WORD + r"[A-Za-z0-9._~+/=\-]{8,}"
    r"|bearer(?:\s*[:=]\s*|\s+)" + _NOT_PLAIN_WORD + r"[A-Za-z0-9._~+/=\-]{8,}"
    r"|" + _CRED_KEYWORD + r"\s*" + _ASSIGN + r"\s*" + _OPEN_QUOTE + _NOT_PLAIN_WORD + _CRED_VALUE + _CRED_END +
    r"|" + _CN_CRED_KEYWORD + r"\s*" + _ASSIGN + r"\s*" + _OPEN_QUOTE + _NOT_PLAIN_WORD + _CRED_VALUE + _CRED_END +
    r"|" + _CN_CRED_KEYWORD + r"\s+" + _OPEN_QUOTE + _NOT_PLAIN_WORD + _CRED_VALUE + _CRED_END,
    re.I,
)

# A structural pass complements the free-text rules. Collapse spelling variants
# such as clientSecret, client_secret and client-secret, but not password_length.
_KEYS = frozenset("""
password passwd passcode pwd secret token apikey accesstoken refreshtoken
secretkey clientsecret npmtoken idtoken privatekey authorization bearer otp
密码 口令 私钥 验证码 密钥 秘钥 令牌
""".split())
_CN = tuple(k for k in _KEYS if not k.isascii())
_QUOTES = frozenset("\"'“”‘’「」『』`")
_SEPARATORS = frozenset(":=")


def _key(s):
    return "".join(c for c in s.casefold() if c.isalnum())


class _PrivateValue(Exception):
    pass


def _pairs(pairs):
    # Called bottom-up, also sees duplicate keys and escaped Unicode field names.
    for k, v in pairs:
        if _key(k) in _KEYS and v is not None and v != "":
            raise _PrivateValue
    return dict(pairs)


_DECODER = json.JSONDecoder(object_pairs_hook=_pairs)
_REPLY_PLACEHOLDERS = frozenset({
    "empty", "null", "none", "missing", "required", "invalid", "expired",
    "wrong", "correct", "optional", "hidden", "masked", "shown", "visible",
    "undefined", "true", "false", "set", "unset", "changed", "updated",
    "reset", "forgotten", "here", "this", "that", "there", "not", "your",
    "my", "any", "all", "every", "some", "more", "less", "long", "short",
    "strong", "weak", "valid", "enabled", "disabled", "str", "int", "float",
    "bool", "bytes", "string", "number", "boolean", "object", "array", "dict",
    "list", "void", "unknown", "never", "minimum", "maximum", "min", "max",
    "type", "types", "value", "values", "field", "fields", "param", "params",
    "variable", "function", "method", "class", "interface", "request",
    "response", "hash", "hashed", "encrypt", "encrypted", "decrypt",
    "decrypted", "salted", "plaintext", "plain", "blank", "default",
    "placeholder", "example", "sample", "dummy", "mock", "fake", "old", "new",
    "revoked", "rotated", "refreshed", "issued", "leaked", "exposed",
    "hardcoded", "readonly", "nullable", "stored", "saved", "sent", "received",
    "needed", "used", "matched", "mismatch", "denied", "failed", "error",
    "jwt", "oauth", "bearer", "cookie", "header", "session", "bcrypt",
    "argon2", "pbkdf2", "scrypt", "sha", "md5", "aes", "rsa", "hmac", "uuid",
    "hex", "base64", "ocr", "svg", "png", "jpg", "gif", "regex", "refresh",
    "rotate", "env", "config", "cfg", "auto", "manual", "local", "remote",
    "authentication", "authorization", "scheme", "flow", "mechanism",
    "credential", "credentials", "standard", "approach", "pattern", "support",
    "supported", "documentation", "docs", "spec", "specification", "rfc",
    "mode", "test", "testing", "example", "demo", "your_token", "your_key",
    "your-token", "your-key", "xxx", "***", "...", "示例", "样例", "演示",
    "占位", "测试", "例子", "样本", "仅作演示", "仅作演示的样本",
})
_REPLY_KEY_VARIANTS = {
    "apikey": r"api[ _-]?key",
    "accesstoken": r"access[ _-]?token",
    "refreshtoken": r"refresh[ _-]?token",
    "secretkey": r"secret[ _-]?key",
    "clientsecret": r"client[ _-]?secret",
    "npmtoken": r"npm[ _-]?token",
    "idtoken": r"id[ _-]?token",
    "privatekey": r"private[ _-]?key",
}
# Derived from the same _KEYS set as the structured parser so a key can never
# be known to one reply guard and forgotten by the other.
_REPLY_KEY_PARTS = sorted(
    [_REPLY_KEY_VARIANTS.get(k, re.escape(k)) for k in _KEYS if k.isascii()]
    + [re.escape(k) for k in _KEYS if not k.isascii()],
    key=len, reverse=True,
)
_REPLY_KEYWORDS = r"(?:" + "|".join(_REPLY_KEY_PARTS) + r")"
_REPLY_KV = re.compile(
    r"(?is)(?<![A-Za-z0-9])(?:[\"'“”‘’])?(?P<key>" + _REPLY_KEYWORDS + r")"
    r"(?:[\"'“”‘’])?\s*(?::|=|：)\s*"
    r"(?P<val>\"[^\"\n]{0,300}\"?|'[^'\n]{0,300}'?|“[^”\n]{0,300}”?|[^\s,，;；}\]]{0,300})"
)


def _reply_value_looks_sensitive(value, quoted=False):
    if value is None or value == "":
        return False
    if not isinstance(value, str):
        return True
    s = value.strip().strip("\"'“”‘’").strip()
    if not s:
        return False
    if s.casefold() in _REPLY_PLACEHOLDERS:
        return False
    if re.fullmatch(r"(?:<[^>]{1,32}>|\$\{[^}]{1,32}\}|\{[^}]{1,32}\}|x{2,}|\*{3,}|\.{3})", s):
        return False
    # Ordinary code references/calls and quoted placeholder strings are not secrets.
    if re.match(r"^(?:os|sys|self|this|process|env|config|settings|request|ctx|window|document)\.", s, re.I):
        return False
    if not quoted and re.fullmatch(r"[A-Za-z_$][\w.$]*(?:\([^)]*\))?", s) and "(" in s:
        return False
    return True


def _reply_pairs(pairs):
    for k, v in pairs:
        if _key(k) in _KEYS and _reply_value_looks_sensitive(v):
            raise _PrivateValue
    return dict(pairs)


_REPLY_DECODER = json.JSONDecoder(object_pairs_hook=_reply_pairs)


def _reply_structured(text):
    """Decode valid/escaped JSON objects (e.g. \\u0074oken) with shared _KEYS."""
    start = text.find("{")
    attempts = 0
    while start >= 0:
        attempts += 1
        if attempts > 256:
            # Too fragmented to inspect completely; stay conservative.
            return True
        try:
            _, end = _REPLY_DECODER.raw_decode(text, start)
        except _PrivateValue:
            return True
        except (RecursionError, ValueError):
            end = start + 1
        start = text.find("{", end)
    return False


def _structured(text):
    # JSON may appear inside Markdown or text. Bound failed parses on malformed data.
    start = text.find("{")
    for _ in range(12):
        if start < 0:
            break
        try:
            _, end = _DECODER.raw_decode(text, start)
        except _PrivateValue:
            return True
        except (RecursionError, ValueError):
            end = start + 1
        start = text.find("{", end)
    else:
        if start >= 0:
            return True  # too fragmented to inspect reliably
    # Also protect incomplete snippets, quoted Python dictionaries and short values.
    for i, char in enumerate(text):
        if char not in _SEPARATORS:
            continue
        left = text[max(0, i-64):i].rstrip()
        if not left:
            continue
        quoted = left[-1] in _QUOTES
        if quoted:
            left = left[:-1].rstrip()
        j = len(left)
        while j and (left[j-1].isalnum() or left[j-1] in "_-"):
            j -= 1
        field = _key(left[j:])
        if field not in _KEYS and not field.endswith(_CN):
            continue
        value = text[i+1:i+100].lstrip()
        if not value or value.startswith(("=", ">")):
            continue
        if quoted:
            if value.split(",")[0].split("}")[0].strip() not in ("null", "None", '""', "''"):
                return True
        elif value[0] in _QUOTES or value[0].isdigit() or not value[0].isascii():
            return True
    return False


def _literal(text):
    # Natural-language declarations with a non-ASCII value. A question about
    # design isn't a value; otherwise err on the side of not recording it.
    for key in _CN:
        offset = 0
        while (pos := text.find(key, offset)) >= 0:
            offset = pos + len(key)
            tail = text[offset:offset+96].lstrip()
            for link in ("设置为", "重置为", "改成了", "改成", "改为", "设为", "换为", "是", "为"):
                if not tail.startswith(link):
                    continue
                val = tail[len(link):].lstrip()
                if val and (val[0] in _QUOTES or not val[0].isascii()):
                    if not val.startswith(("怎么", "如何", "否", "什么", "不是", "自动刷新")):
                        return True
                break
    return False


def sensitive(text):
    if not text:
        return False
    clean = unicodedata.normalize("NFKC", text)
    if len(clean) > 32768:
        # Never forward an unbounded historical blob that we could not inspect.
        return True
    return bool(SECRET.search(text) or (clean != text and SECRET.search(clean))
                or _structured(clean) or _literal(clean))


def sensitive_reply(text):
    """Guard for assistant replies: real credentials yes, normal code/examples no.

    A single generic key/value scanner covers valid JSON, malformed/truncated
    JSON and quoted Python dicts without a fragment-count escape hatch. It only
    runs for replies; user prompts keep the stricter structured guard.
    """
    if not text:
        return False
    clean = unicodedata.normalize("NFKC", text)
    if len(clean) > 32768:
        return True
    if SECRET.search(text) or (clean != text and SECRET.search(clean)):
        return True
    for source in (text, clean) if clean != text else (clean,):
        for match in _REPLY_KV.finditer(source):
            val = match.group("val")
            quoted = val[:1] in "\"'“"
            if _reply_value_looks_sensitive(val, quoted=quoted):
                return True
        if _reply_structured(source):
            return True
    return bool(_literal(clean))


def optout(text):
    return bool(OPTOUT.search(unicodedata.normalize("NFKC", text)))

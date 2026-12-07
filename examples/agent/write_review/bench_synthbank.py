"""A bank of small, fully specified functions for the synthetic collaboration tasks.

Each entry is one module: its name, the specification a writer sees, a reference
implementation, and the tests that define "done". The tasks built from it
(``bench_synthgen.py``) are made of independent pieces on purpose, so that the size of
a task and the number of writers can be varied without anything else changing. Nothing
here is hard for a person; what varies is how much of it one agent has to hold at once.
"""

from __future__ import annotations

import ast


class Entry:
    def __init__(self, name, spec, gold, tests):
        self.name = name
        self.spec = " ".join(spec.split())
        self.gold = gold.strip("\n") + "\n"
        self.tests = tests.strip("\n")

    def stub(self):
        """The module a writer starts from: the same signatures, the specification as
        the docstring, and bodies that raise `NotImplementedError`."""
        tree = ast.parse(self.gold)
        lines = []
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
                continue
            args = ast.unparse(node.args)
            returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
            lines.append(f'def {node.name}({args}){returns}:\n    r"""{self.spec}"""\n')
            lines.append("    raise NotImplementedError\n\n")
        return "\n".join(lines).rstrip("\n") + "\n"

    def lines(self):
        """The number of non-blank lines of the reference implementation: the weight
        used to balance the writers."""
        return sum(1 for line in self.gold.splitlines() if line.strip())

    def test(self):
        return f"def test_{self.name}():\n{self.tests}\n"


def _entries():
    return [
        Entry(
            "slugify",
            '`slugify(text) -> str`: lowercase the text, replace every run of characters that are not ASCII letters or digits with a single hyphen, and strip leading and trailing hyphens. `"Hello, World!"` -> `"hello-world"`, `"  A__B  "` -> `"a-b"`, `""` -> `""`. A non-string -> ValueError.',
            r"""
import re


def slugify(text):
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
""",
            r"""
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("  A__B  ") == "a-b"
    assert slugify("") == ""
    assert slugify("Version 2.0.1") == "version-2-0-1"
    with pytest.raises(ValueError):
        slugify(None)
""",
        ),
        Entry(
            "truncate",
            '`truncate(text, width, suffix="...") -> str`: return `text` unchanged when `len(text) <= width`; otherwise return the first `width - len(suffix)` characters followed by `suffix`. A `width` smaller than `len(suffix)` -> ValueError.',
            r"""
def truncate(text, width, suffix="..."):
    if width < len(suffix):
        raise ValueError("width is smaller than the suffix")
    if len(text) <= width:
        return text
    return text[: width - len(suffix)] + suffix
""",
            r"""
    assert truncate("hello world", 8) == "hello..."
    assert truncate("hello", 10, suffix="…") == "hello"
    assert truncate("abcdef", 4, suffix="") == "abcd"
    assert truncate("hello world", 11) == "hello world"
    with pytest.raises(ValueError):
        truncate("hello", 2)
""",
        ),
        Entry(
            "title_case",
            '`title_case(text) -> str`: capitalize the first character of every word and lowercase the rest, except that the words `a`, `an`, `the`, `of`, `and`, `in` and `to` stay lowercase unless they are the first or the last word. Words are separated by whitespace. `"the lord of the rings"` -> `"The Lord of the Rings"`, `"a tale of two cities"` -> `"A Tale of Two Cities"`, `""` -> `""`.',
            r"""
SMALL = {"a", "an", "the", "of", "and", "in", "to"}


def title_case(text):
    words = text.split()
    titled = []
    for index, word in enumerate(words):
        word = word.lower()
        if word in SMALL and 0 < index < len(words) - 1:
            titled.append(word)
        else:
            titled.append(word[:1].upper() + word[1:])
    return " ".join(titled)
""",
            r"""
    assert title_case("the lord of the rings") == "The Lord of the Rings"
    assert title_case("a tale of two cities") == "A Tale of Two Cities"
    assert title_case("war and peace") == "War and Peace"
    assert title_case("to be or not to be") == "To Be Or Not to Be"
    assert title_case("") == ""
""",
        ),
        Entry(
            "is_palindrome",
            '`is_palindrome(text) -> bool`: True when the ASCII letters and digits of `text`, lowercased, read the same forwards and backwards; every other character is ignored. `"A man, a plan, a canal: Panama"` -> True, `"0P"` -> False, `""` -> True. A non-string -> ValueError.',
            r"""
def is_palindrome(text):
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    kept = [ch for ch in text.lower() if ch.isascii() and ch.isalnum()]
    return kept == kept[::-1]
""",
            r"""
    assert is_palindrome("A man, a plan, a canal: Panama")
    assert not is_palindrome("hello")
    assert is_palindrome("")
    assert not is_palindrome("0P")
    assert is_palindrome("No 'x' in Nixon")
    with pytest.raises(ValueError):
        is_palindrome(5)
""",
        ),
        Entry(
            "reverse_words",
            '`reverse_words(text) -> str`: split the text on whitespace and join the words in reverse order with single spaces. Empty or whitespace-only text -> `""`. `"  a  b c "` -> `"c b a"`.',
            r"""
def reverse_words(text):
    return " ".join(reversed(text.split()))
""",
            r"""
    assert reverse_words("  a  b c ") == "c b a"
    assert reverse_words("") == ""
    assert reverse_words("   ") == ""
    assert reverse_words("x") == "x"
""",
        ),
        Entry(
            "camel_to_snake",
            '`camel_to_snake(name) -> str`: insert an underscore before an uppercase letter when the character before it is a lowercase letter or a digit, and also before an uppercase letter that follows another uppercase letter and is followed by a lowercase letter; then lowercase everything. `"parseHTMLFile"` -> `"parse_html_file"`, `"HTTPServer"` -> `"http_server"`, `"getHTTPResponseCode"` -> `"get_http_response_code"`, `"already_snake"` -> `"already_snake"`.',
            r"""
def camel_to_snake(name):
    out = []
    for index, ch in enumerate(name):
        if ch.isupper() and index:
            before = name[index - 1]
            after = name[index + 1] if index + 1 < len(name) else ""
            if before.islower() or before.isdigit():
                out.append("_")
            elif before.isupper() and after.islower():
                out.append("_")
        out.append(ch)
    return "".join(out).lower()
""",
            r"""
    assert camel_to_snake("parseHTMLFile") == "parse_html_file"
    assert camel_to_snake("v2Beta") == "v2_beta"
    assert camel_to_snake("HTTPServer") == "http_server"
    assert camel_to_snake("already_snake") == "already_snake"
    assert camel_to_snake("getHTTPResponseCode") == "get_http_response_code"
    assert camel_to_snake("A") == "a"
    assert camel_to_snake("iOS9") == "i_os9"
""",
        ),
        Entry(
            "snake_to_camel",
            '`snake_to_camel(name) -> str`: remove every underscore and capitalize the letter that follows it; the first character keeps its case. `"parse_ipv4"` -> `"parseIpv4"`, `"HTTP_server"` -> `"HTTPServer"`, `"a__b"` -> `"aB"`, `"no_underscores"` -> `"noUnderscores"`.',
            r"""
def snake_to_camel(name):
    parts = name.split("_")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])
""",
            r"""
    assert snake_to_camel("parse_ipv4") == "parseIpv4"
    assert snake_to_camel("HTTP_server") == "HTTPServer"
    assert snake_to_camel("no_underscores") == "noUnderscores"
    assert snake_to_camel("a__b") == "aB"
    assert snake_to_camel("_x") == "X"
""",
        ),
        Entry(
            "indent",
            '`indent(text, prefix="    ") -> str`: put `prefix` in front of every line that has non-whitespace characters; empty or whitespace-only lines are returned as they are, and line endings are kept. `"a\\n\\nb\\n"` with `"> "` -> `"> a\\n\\n> b\\n"`.',
            r"""
def indent(text, prefix="    "):
    return "".join(
        prefix + line if line.strip() else line
        for line in text.splitlines(keepends=True)
    )
""",
            r"""
    assert indent("a\n\nb\n", "> ") == "> a\n\n> b\n"
    assert indent("", "> ") == ""
    assert indent("x", "-- ") == "-- x"
    assert indent("a\n   \nb", ">") == ">a\n   \n>b"
""",
        ),
        Entry(
            "wrap",
            '`wrap(text, width) -> list[str]`: greedy word wrap. Split the text on whitespace and fill each line with as many words as fit in `width` characters (spaces count). A word longer than `width` gets a line of its own, unbroken. Empty text -> `[]`; `width < 1` -> ValueError. `"the quick brown fox"` with `10` -> `["the quick", "brown fox"]`.',
            r"""
def wrap(text, width):
    if width < 1:
        raise ValueError("width must be positive")
    lines, current = [], ""
    for word in text.split():
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines
""",
            r"""
    assert wrap("the quick brown fox", 10) == ["the quick", "brown fox"]
    assert wrap("aaa bbb ccc ddd", 7) == ["aaa bbb", "ccc ddd"]
    assert wrap("", 5) == []
    assert wrap("abcdefghij k", 5) == ["abcdefghij", "k"]
    with pytest.raises(ValueError):
        wrap("a b", 0)
""",
        ),
        Entry(
            "strip_comments",
            r"""`strip_comments(line, marker="#") -> str`: remove everything from the first `marker` that is outside a single- or double-quoted string, then strip trailing whitespace. Inside a quoted string a backslash escapes the next character. An empty `marker` -> ValueError. `"x = 1  # note"` -> `"x = 1"`, `"s = \"a # b\" # c"` -> `"s = \"a # b\""`.""",
            r"""
def strip_comments(line, marker="#"):
    if not marker:
        raise ValueError("marker must not be empty")
    quote = None
    index = 0
    while index < len(line):
        ch = line[index]
        if quote:
            if ch == "\\":
                index += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif line.startswith(marker, index):
            return line[:index].rstrip()
        index += 1
    return line.rstrip()
""",
            r"""
    assert strip_comments("x = 1  # comment") == "x = 1"
    assert strip_comments('s = "a # b" # c') == 's = "a # b"'
    assert strip_comments("s = 'it\\'s # fine' # tail") == "s = 'it\\'s # fine'"
    assert strip_comments("no comment  ") == "no comment"
    assert strip_comments("x = 1 // note", marker="//") == "x = 1"
    with pytest.raises(ValueError):
        strip_comments("a", marker="")
""",
        ),
        Entry(
            "levenshtein",
            '`levenshtein(a, b) -> int`: the edit distance between two strings, where an insertion, a deletion and a substitution each cost 1. `("kitten", "sitting")` -> `3`, `("", "abc")` -> `3`, `("abc", "abc")` -> `0`.',
            r"""
def levenshtein(a, b):
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, 1):
        current = [i]
        for j, ch_b in enumerate(b, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (ch_a != ch_b),
                )
            )
        previous = current
    return previous[-1]
""",
            r"""
    assert levenshtein("kitten", "sitting") == 3
    assert levenshtein("", "abc") == 3
    assert levenshtein("abc", "abc") == 0
    assert levenshtein("flaw", "lawn") == 2
    assert levenshtein("a", "") == 1
""",
        ),
        Entry(
            "common_prefix",
            '`common_prefix(strings) -> str`: the longest string that is a prefix of every string in the list; `""` for an empty list. `["interstellar", "interstate", "internal"]` -> `"inter"`.',
            r"""
def common_prefix(strings):
    if not strings:
        return ""
    prefix = strings[0]
    for other in strings[1:]:
        while not other.startswith(prefix):
            prefix = prefix[:-1]
    return prefix
""",
            r"""
    assert common_prefix(["interstellar", "interstate", "internal"]) == "inter"
    assert common_prefix([]) == ""
    assert common_prefix(["abc"]) == "abc"
    assert common_prefix(["abc", "xyz"]) == ""
""",
        ),
        Entry(
            "roman_to_int",
            '`roman_to_int(text) -> int`: parse a Roman numeral from 1 to 3999 written with the symbols `I V X L C D M`, in either case. Subtractive pairs such as `IV`, `IX`, `XL`, `CM` are allowed. An empty string, an unknown symbol, a value outside the range, or a non-canonical numeral such as `"IIII"` or `"IC"` -> ValueError. `"XIV"` -> `14`, `"MCMXCIV"` -> `1994`, `"mmxxiv"` -> `2024`.',
            r"""
VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
CANONICAL = [
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
    (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
]


def roman_to_int(text):
    if not isinstance(text, str) or not text:
        raise ValueError("not a roman numeral")
    try:
        digits = [VALUES[ch] for ch in text.lower()]
    except KeyError:
        raise ValueError("unknown symbol") from None
    total = 0
    for index, value in enumerate(digits):
        if index + 1 < len(digits) and digits[index + 1] > value:
            total -= value
        else:
            total += value
    if not 1 <= total <= 3999:
        raise ValueError("out of range")
    rest, canonical = total, ""
    for value, symbol in CANONICAL:
        while rest >= value:
            canonical += symbol
            rest -= value
    if canonical.lower() != text.lower():
        raise ValueError("non-canonical numeral")
    return total
""",
            r"""
    assert roman_to_int("XIV") == 14
    assert roman_to_int("MCMXCIV") == 1994
    assert roman_to_int("mmxxiv") == 2024
    assert roman_to_int("MMMCMXCIX") == 3999
    for bad in ("", "IIII", "IC", "ABC"):
        with pytest.raises(ValueError):
            roman_to_int(bad)
""",
        ),
        Entry(
            "int_to_roman",
            '`int_to_roman(n) -> str`: the canonical Roman numeral of `n` for 1 <= n <= 3999, in subtractive notation and upper case. `4` -> `"IV"`, `9` -> `"IX"`, `1994` -> `"MCMXCIV"`. Booleans, non-integers and values outside the range -> ValueError.',
            r"""
CANONICAL = [
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
    (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
]


def int_to_roman(n):
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 3999:
        raise ValueError("n must be an integer from 1 to 3999")
    out = ""
    for value, symbol in CANONICAL:
        while n >= value:
            out += symbol
            n -= value
    return out
""",
            r"""
    assert int_to_roman(4) == "IV"
    assert int_to_roman(9) == "IX"
    assert int_to_roman(14) == "XIV"
    assert int_to_roman(1994) == "MCMXCIV"
    assert int_to_roman(3999) == "MMMCMXCIX"
    for bad in (0, 4000, True, "5", 2.5):
        with pytest.raises(ValueError):
            int_to_roman(bad)
""",
        ),
        Entry(
            "word_frequencies",
            '`word_frequencies(text) -> dict[str, int]`: count the words of the text, where a word is a maximal run of ASCII letters or digits, lowercased. `"a b a"` -> `{"a": 2, "b": 1}`, `"Hello, hello!"` -> `{"hello": 2}`, `""` -> `{}`.',
            r"""
import re
from collections import Counter


def word_frequencies(text):
    return dict(Counter(re.findall(r"[A-Za-z0-9]+", text.lower())))
""",
            r"""
    assert word_frequencies("a b a") == {"a": 2, "b": 1}
    assert word_frequencies("Hello, hello!") == {"hello": 2}
    assert word_frequencies("") == {}
    assert word_frequencies("ab1 ab1 c") == {"ab1": 2, "c": 1}
""",
        ),
        Entry(
            "top_k",
            '`top_k(words, k) -> list[str]`: the `k` most common words, most common first; ties are broken alphabetically. `k` must be a positive integer (a boolean is not accepted); a `k` larger than the number of distinct words returns all of them. `(["a", "b", "a", "c", "b", "a"], 2)` -> `["a", "b"]`.',
            r"""
from collections import Counter


def top_k(words, k):
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        raise ValueError("k must be a positive integer")
    counts = Counter(words)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ordered[:k]]
""",
            r"""
    assert top_k(["a", "b", "a", "c", "b", "a"], 2) == ["a", "b"]
    assert top_k(["b", "a"], 1) == ["a"]
    assert top_k(["x"], 5) == ["x"]
    with pytest.raises(ValueError):
        top_k(["a"], 0)
""",
        ),
        Entry(
            "format_bytes",
            '`format_bytes(n) -> str`: a non-negative integer as a size. Below 1024 return `"<n> B"`; above that use KiB, MiB, GiB or TiB with exactly one decimal, choosing the largest unit that keeps the value below 1024. `0` -> `"0 B"`, `1536` -> `"1.5 KiB"`, `1048576` -> `"1.0 MiB"`. A negative or non-integer value -> ValueError.',
            r"""
def format_bytes(n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n must be a non-negative integer")
    if n < 1024:
        return f"{n} B"
    value = float(n)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024.0
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}"
""",
            r"""
    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KiB"
    assert format_bytes(1048576) == "1.0 MiB"
    with pytest.raises(ValueError):
        format_bytes(-1)
""",
        ),
        Entry(
            "parse_duration",
            '`parse_duration(text) -> int`: parse a duration written as one or more integer-and-unit parts with the units `s`, `m`, `h` and `d`; whitespace is allowed between parts. `"45s"` -> `45`, `"1h30m"` -> `5400`, `"2d"` -> `172800`, `" 1h 30m "` -> `5400`. Anything else (an empty or non-string value, an unknown unit, trailing characters) -> ValueError.',
            r"""
import re


def parse_duration(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty duration")
    parts = re.findall(r"(\d+)([smhd])", text)
    joined = re.sub(r"\s+", "", "".join(n + u for n, u in parts))
    if not parts or joined != re.sub(r"\s+", "", text):
        raise ValueError("invalid duration")
    scale = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    return sum(int(n) * scale[u] for n, u in parts)
""",
            r"""
    assert parse_duration("45s") == 45
    assert parse_duration("1h30m") == 5400
    assert parse_duration("2d") == 172800
    assert parse_duration(" 1h 30m ") == 5400
    for bad in ("1x", "", "5", "1h 30"):
        with pytest.raises(ValueError):
            parse_duration(bad)
""",
        ),
        Entry(
            "parse_size",
            '`parse_size(text) -> int`: parse a size written as a non-negative decimal number (digits with an optional fractional part) followed by an optional unit, with optional whitespace between them. `B` or no unit means bytes; `KB`, `MB`, `GB`, `TB` are powers of 1000; `KiB`, `MiB`, `GiB`, `TiB` are powers of 1024; the unit is case-insensitive. Return the size in bytes rounded to the nearest integer with `round()`. `"1.5 KiB"` -> `1536`, `"20 MB"` -> `20000000`, `"512"` -> `512`. A malformed number, a negative value, or an unknown unit -> ValueError.',
            r"""
import re

UNITS = {
    "b": 1,
    "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
    "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4,
}
SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*$")


def parse_size(text):
    match = SIZE.match(text) if isinstance(text, str) else None
    if not match:
        raise ValueError("malformed size")
    number, unit = match.groups()
    key = (unit or "B").lower()
    if key not in UNITS:
        raise ValueError("unknown unit")
    return round(float(number) * UNITS[key])
""",
            r"""
    assert parse_size("1.5 KiB") == 1536
    assert parse_size("20 MB") == 20000000
    assert parse_size("2Kib") == 2048
    assert parse_size("512") == 512
    assert parse_size("0 B") == 0
    for bad in ("-1 KB", "1 XB", "1.2.3 MB", ""):
        with pytest.raises(ValueError):
            parse_size(bad)
""",
        ),
        Entry(
            "parse_ipv4",
            '`parse_ipv4(text) -> tuple[int, int, int, int]`: parse a dotted-quad IPv4 address: four decimal octets from 0 to 255, no leading zeros except a single `0`, no extra characters. `"192.168.0.1"` -> `(192, 168, 0, 1)`. Anything else -> ValueError.',
            r"""
def parse_ipv4(text):
    if not isinstance(text, str):
        raise ValueError("not an address")
    parts = text.split(".")
    if len(parts) != 4:
        raise ValueError("need four octets")
    octets = []
    for part in parts:
        if (
            len(part) > 1
            and part[0] == "0"
            or not part.isascii()
            or not part.isdigit()
            or int(part) > 255
        ):
            raise ValueError("bad octet")
        octets.append(int(part))
    return tuple(octets)
""",
            r"""
    assert parse_ipv4("192.168.0.1") == (192, 168, 0, 1)
    assert parse_ipv4("0.0.0.0") == (0, 0, 0, 0)
    assert parse_ipv4("255.255.255.255") == (255, 255, 255, 255)
    for bad in ("256.1.1.1", "01.2.3.4", "1.2.3", "1.2.3.4.5", "a.b.c.d", "1.2.3.4 "):
        with pytest.raises(ValueError):
            parse_ipv4(bad)
""",
        ),
        Entry(
            "format_ipv4",
            '`format_ipv4(octets) -> str`: four integers from 0 to 255 joined with dots. `(192, 168, 0, 1)` -> `"192.168.0.1"`. A wrong length, booleans, non-integers and out-of-range values -> ValueError.',
            r"""
def format_ipv4(octets):
    values = list(octets)
    if len(values) != 4:
        raise ValueError("need four octets")
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
            raise ValueError("bad octet")
    return ".".join(str(value) for value in values)
""",
            r"""
    assert format_ipv4((192, 168, 0, 1)) == "192.168.0.1"
    assert format_ipv4([0, 0, 0, 0]) == "0.0.0.0"
    for bad in ((1, 2, 3), (256, 0, 0, 0), (-1, 0, 0, 0), (True, 0, 0, 0), ("1", 2, 3, 4)):
        with pytest.raises(ValueError):
            format_ipv4(bad)
""",
        ),
        Entry(
            "parse_list",
            '`parse_list(text, sep=",") -> list[str]`: split the text on `sep`, strip whitespace from every piece and drop the empty ones. `"a, b,, c"` -> `["a", "b", "c"]`, `""` -> `[]`. An empty separator -> ValueError.',
            r"""
def parse_list(text, sep=","):
    if not sep:
        raise ValueError("sep must not be empty")
    return [piece.strip() for piece in text.split(sep) if piece.strip()]
""",
            r"""
    assert parse_list("a, b,, c") == ["a", "b", "c"]
    assert parse_list("") == []
    assert parse_list("x") == ["x"]
    assert parse_list("a;b ;", sep=";") == ["a", "b"]
    with pytest.raises(ValueError):
        parse_list("a", sep="")
""",
        ),
        Entry(
            "parse_kv",
            '`parse_kv(text, sep=";", pair="=") -> dict[str, str]`: parse `key=value` pairs separated by `sep`; whitespace around keys and values is stripped and empty pieces are ignored. A piece without `pair`, a key that appears twice, or an empty `sep` or `pair` -> ValueError. `"a=1; b = 2"` -> `{"a": "1", "b": "2"}`, `"a="` -> `{"a": ""}`.',
            r"""
def parse_kv(text, sep=";", pair="="):
    if not sep or not pair:
        raise ValueError("separators must not be empty")
    out = {}
    for piece in text.split(sep):
        if not piece.strip():
            continue
        if pair not in piece:
            raise ValueError("missing pair separator")
        key, value = piece.split(pair, 1)
        key, value = key.strip(), value.strip()
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out
""",
            r"""
    assert parse_kv("a=1; b = 2") == {"a": "1", "b": "2"}
    assert parse_kv("") == {}
    assert parse_kv("a=") == {"a": ""}
    assert parse_kv("x: 1", sep=",", pair=":") == {"x": "1"}
    for bad in ("a=1;a=2", "a=1;b"):
        with pytest.raises(ValueError):
            parse_kv(bad)
""",
        ),
        Entry(
            "parse_bool",
            '`parse_bool(text) -> bool`: `"true"`, `"yes"`, `"on"` and `"1"` -> True; `"false"`, `"no"`, `"off"` and `"0"` -> False; in any case, with surrounding whitespace ignored. Anything else -> ValueError.',
            r"""
TRUE = {"true", "yes", "on", "1"}
FALSE = {"false", "no", "off", "0"}


def parse_bool(text):
    if isinstance(text, str):
        value = text.strip().lower()
        if value in TRUE:
            return True
        if value in FALSE:
            return False
    raise ValueError("not a boolean")
""",
            r"""
    assert parse_bool("True") is True
    assert parse_bool(" NO ") is False
    assert parse_bool("on") is True
    assert parse_bool("0") is False
    for bad in ("yes!", "", "2", None):
        with pytest.raises(ValueError):
            parse_bool(bad)
""",
        ),
        Entry(
            "parse_range",
            '`parse_range(text, sep="-") -> tuple[int, int]`: parse `lo<sep>hi` with optional surrounding whitespace; both bounds are integers and `lo <= hi`. `"1-5"` -> `(1, 5)`, `" 3 - 3 "` -> `(3, 3)`. Anything else (a missing bound, `lo > hi`, extra parts) -> ValueError. Negative bounds are not supported.',
            r"""
def parse_range(text, sep="-"):
    parts = text.split(sep) if isinstance(text, str) else []
    if len(parts) != 2:
        raise ValueError("malformed range")
    try:
        low, high = int(parts[0].strip()), int(parts[1].strip())
    except ValueError:
        raise ValueError("malformed range") from None
    if low > high:
        raise ValueError("low exceeds high")
    return low, high
""",
            r"""
    assert parse_range("1-5") == (1, 5)
    assert parse_range(" 3 - 3 ") == (3, 3)
    assert parse_range("2:9", sep=":") == (2, 9)
    for bad in ("5-1", "a-b", "1", "1-2-3", ""):
        with pytest.raises(ValueError):
            parse_range(bad)
""",
        ),
        Entry(
            "mask_email",
            '`mask_email(email) -> str`: keep the first and the last character of the local part, replace what is between them with three asterisks, and keep the domain: `"john@example.com"` -> `"j***n@example.com"`. A local part of one or two characters becomes a single asterisk (`"ab@x.com"` -> `"*@x.com"`). An address without exactly one `@`, with an empty local part, or with an empty domain -> ValueError.',
            r"""
def mask_email(email):
    if not isinstance(email, str):
        raise ValueError("not an address")
    local, at, domain = email.partition("@")
    if not at or "@" in domain or not local or not domain:
        raise ValueError("malformed address")
    if len(local) <= 2:
        masked = "*"
    else:
        masked = local[0] + "***" + local[-1]
    return f"{masked}@{domain}"
""",
            r"""
    assert mask_email("john.doe@example.com") == "j***e@example.com"
    assert mask_email("john@example.com") == "j***n@example.com"
    assert mask_email("ab@x.com") == "*@x.com"
    for bad in ("no-at-sign.com", "@x.com", "a@", "a@b@c"):
        with pytest.raises(ValueError):
            mask_email(bad)
""",
        ),
        Entry(
            "pluralize",
            "`pluralize(word, n) -> str`: return `word` when `n == 1`, otherwise its plural. Irregular: `person` -> `people`, `child` -> `children`, `foot` -> `feet`, `tooth` -> `teeth`, `mouse` -> `mice`. A word ending in `s`, `x`, `z`, `ch` or `sh` gets `es`; a word ending in a consonant followed by `y` drops the `y` and gets `ies`; every other word gets `s`. `n` must be a non-negative integer, otherwise ValueError.",
            r"""
IRREGULAR = {
    "person": "people",
    "child": "children",
    "foot": "feet",
    "tooth": "teeth",
    "mouse": "mice",
}


def pluralize(word, n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n must be a non-negative integer")
    if n == 1:
        return word
    if word.lower() in IRREGULAR:
        return IRREGULAR[word.lower()]
    if word.endswith(("s", "x", "z", "ch", "sh")):
        return word + "es"
    if len(word) > 1 and word[-1] == "y" and word[-2] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"
""",
            r"""
    assert pluralize("cat", 2) == "cats"
    assert pluralize("box", 2) == "boxes"
    assert pluralize("baby", 2) == "babies"
    assert pluralize("day", 2) == "days"
    assert pluralize("person", 3) == "people"
    assert pluralize("child", 1) == "child"
    assert pluralize("foot", 0) == "feet"
    for bad in (-1, 1.5):
        with pytest.raises(ValueError):
            pluralize("cat", bad)
""",
        ),
        Entry(
            "ordinal",
            '`ordinal(n) -> str`: the number followed by its English ordinal suffix: `1` -> `"1st"`, `2` -> `"2nd"`, `3` -> `"3rd"`, `4` -> `"4th"`, and `11`, `12`, `13` -> `"th"`. `0` -> `"0th"`. A negative or non-integer value (booleans included) -> ValueError.',
            r"""
def ordinal(n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n must be a non-negative integer")
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
""",
            r"""
    assert ordinal(0) == "0th"
    assert ordinal(1) == "1st"
    assert ordinal(2) == "2nd"
    assert ordinal(3) == "3rd"
    assert ordinal(4) == "4th"
    assert ordinal(11) == "11th"
    assert ordinal(12) == "12th"
    assert ordinal(13) == "13th"
    assert ordinal(21) == "21st"
    assert ordinal(111) == "111th"
    assert ordinal(113) == "113th"
    for bad in (-1, 2.5, True):
        with pytest.raises(ValueError):
            ordinal(bad)
""",
        ),
        Entry(
            "clamp",
            "`clamp(value, low, high)`: return `value` limited to the closed interval `[low, high]`: below `low` -> `low`, above `high` -> `high`, otherwise unchanged. `low > high` -> ValueError. `(5, 1, 3)` -> `3`.",
            r"""
def clamp(value, low, high):
    if low > high:
        raise ValueError("low must not exceed high")
    return min(max(value, low), high)
""",
            r"""
    assert clamp(5, 1, 3) == 3
    assert clamp(0, 1, 3) == 1
    assert clamp(2, 1, 3) == 2
    assert clamp("m", "a", "k") == "k"
    with pytest.raises(ValueError):
        clamp(1, 3, 1)
""",
        ),
        Entry(
            "moving_average",
            "`moving_average(values, window) -> list[float]`: the average of every consecutive window of `window` values, as floats. `window` must be a positive integer (a boolean is not accepted), otherwise ValueError; a window larger than the number of values -> `[]`. `([1, 2, 3, 4], 2)` -> `[1.5, 2.5, 3.5]`.",
            r"""
def moving_average(values, window):
    if isinstance(window, bool) or not isinstance(window, int) or window <= 0:
        raise ValueError("window must be a positive integer")
    values = list(values)
    if window > len(values):
        return []
    return [
        sum(values[i : i + window]) / window
        for i in range(len(values) - window + 1)
    ]
""",
            r"""
    assert moving_average([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5]
    assert moving_average([1, 2], 3) == []
    assert moving_average([4], 1) == [4.0]
    with pytest.raises(ValueError):
        moving_average([1, 2], 0)
""",
        ),
        Entry(
            "merge_intervals",
            "`merge_intervals(intervals) -> list[tuple]`: sort the intervals and merge the ones that overlap or touch; each interval is a pair `(start, end)` with `start <= end`, otherwise ValueError. `([(1, 3), (2, 6), (8, 10)])` -> `[(1, 6), (8, 10)]`, `([])` -> `[]`.",
            r"""
def merge_intervals(intervals):
    pairs = []
    for item in intervals:
        if len(item) != 2:
            raise ValueError("each interval needs two endpoints")
        start, end = item
        if start > end:
            raise ValueError("start must not exceed end")
        pairs.append((start, end))
    pairs.sort()
    merged = []
    for start, end in pairs:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
""",
            r"""
    assert merge_intervals([(1, 3), (2, 6), (8, 10)]) == [(1, 6), (8, 10)]
    assert merge_intervals([(1, 3), (3, 5)]) == [(1, 5)]
    assert merge_intervals([(5, 7), (1, 2)]) == [(1, 2), (5, 7)]
    assert merge_intervals([]) == []
    with pytest.raises(ValueError):
        merge_intervals([(3, 1)])
""",
        ),
        Entry(
            "chunk",
            "`chunk(seq, size) -> list[list]`: consecutive chunks of `size` items; the last one may be shorter; empty input -> `[]`. `size` must be a positive integer (a boolean is not accepted), otherwise ValueError. `([1, 2, 3, 4, 5], 2)` -> `[[1, 2], [3, 4], [5]]`.",
            r"""
def chunk(seq, size):
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError("size must be a positive integer")
    seq = list(seq)
    return [seq[i : i + size] for i in range(0, len(seq), size)]
""",
            r"""
    assert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert chunk([], 2) == []
    assert chunk("abc", 2) == [["a", "b"], ["c"]]
    with pytest.raises(ValueError):
        chunk([1], 0)
""",
        ),
        Entry(
            "percent",
            "`percent(part, whole, digits=1) -> float`: `100 * part / whole` rounded to `digits` decimal places, as a float. `whole == 0` -> ValueError. `(1, 4)` -> `25.0`, `(2, 3, 2)` -> `66.67`, `(5, 7, 3)` -> `71.429`.",
            r"""
def percent(part, whole, digits=1):
    if whole == 0:
        raise ValueError("whole must not be zero")
    return round(100 * part / whole, digits)
""",
            r"""
    assert percent(1, 4) == 25.0
    assert percent(2, 3, 2) == 66.67
    assert percent(5, 7, 3) == 71.429
    assert percent(1, 8, 2) == 12.5
    with pytest.raises(ValueError):
        percent(1, 0)
""",
        ),
        Entry(
            "divmod_safe",
            "`divmod_safe(a, b) -> tuple[int, int]`: the quotient and the remainder of `a // b` and `a % b` for integers, exactly as the built-in `divmod` returns them. `b == 0` -> ValueError. `(7, 3)` -> `(2, 1)`, `(-7, 3)` -> `(-3, 2)`.",
            r"""
def divmod_safe(a, b):
    if b == 0:
        raise ValueError("division by zero")
    return divmod(a, b)
""",
            r"""
    assert divmod_safe(7, 3) == (2, 1)
    assert divmod_safe(-7, 3) == (-3, 2)
    assert divmod_safe(7, -3) == (-3, -2)
    assert divmod_safe(0, 5) == (0, 0)
    with pytest.raises(ValueError):
        divmod_safe(1, 0)
""",
        ),
        Entry(
            "is_prime",
            "`is_prime(n) -> bool`: True for a prime integer. Integers below 2, booleans and non-integers -> False (not an error).",
            r"""
def is_prime(n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 2:
        return False
    divisor = 2
    while divisor * divisor <= n:
        if n % divisor == 0:
            return False
        divisor += 1
    return True
""",
            r"""
    assert is_prime(2)
    assert is_prime(17)
    assert is_prime(97)
    assert not is_prime(1)
    assert not is_prime(0)
    assert not is_prime(-7)
    assert not is_prime(9)
    assert not is_prime(25)
    assert not is_prime(3.0)
    assert not is_prime(True)
""",
        ),
        Entry(
            "primes_upto",
            "`primes_upto(n) -> list[int]`: every prime not larger than `n`, ascending; `n < 2` -> `[]`. A negative or non-integer `n` (booleans included) -> ValueError. `30` -> `[2, 3, 5, 7, 11, 13, 17, 19, 23, 29]`.",
            r"""
def primes_upto(n):
    if isinstance(n, bool) or not isinstance(n, int):
        raise ValueError("n must be an integer")
    if n < 0:
        raise ValueError("n must be non-negative")
    sieve = [True] * (n + 1)
    sieve[:2] = [False] * min(2, n + 1)
    value = 2
    while value * value <= n:
        if sieve[value]:
            sieve[value * value :: value] = [False] * len(sieve[value * value :: value])
        value += 1
    return [value for value in range(2, n + 1) if sieve[value]]
""",
            r"""
    assert primes_upto(30) == [2, 3, 5, 7, 11, 13, 17, 19, 23, 29]
    assert primes_upto(1) == []
    assert primes_upto(2) == [2]
    for bad in (-1, 2.5, True):
        with pytest.raises(ValueError):
            primes_upto(bad)
""",
        ),
        Entry(
            "fib",
            "`fib(n) -> int`: the `n`-th Fibonacci number with `fib(0) == 0` and `fib(1) == 1`; a negative or non-integer `n` (booleans included) -> ValueError. `fib(10)` -> `55`, `fib(30)` -> `832040`.",
            r"""
def fib(n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n must be a non-negative integer")
    current, following = 0, 1
    for _ in range(n):
        current, following = following, current + following
    return current
""",
            r"""
    assert fib(0) == 0
    assert fib(1) == 1
    assert fib(10) == 55
    assert fib(30) == 832040
    for bad in (-1, 2.5, True):
        with pytest.raises(ValueError):
            fib(bad)
""",
        ),
        Entry(
            "factorial",
            "`factorial(n) -> int`: `n!` for a non-negative integer (using `math.factorial` is fine). A negative or non-integer `n` (booleans included) -> ValueError. `5` -> `120`.",
            r"""
import math


def factorial(n):
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("n must be a non-negative integer")
    return math.factorial(n)
""",
            r"""
    assert factorial(0) == 1
    assert factorial(5) == 120
    assert factorial(20) == 2432902008176640000
    for bad in (-1, 1.5, True):
        with pytest.raises(ValueError):
            factorial(bad)
""",
        ),
        Entry(
            "gcd",
            "`gcd(a, b) -> int`: the greatest common divisor of two integers, always non-negative; `gcd(0, 0) == 0`.",
            r"""
import math


def gcd(a, b):
    return math.gcd(a, b)
""",
            r"""
    assert gcd(12, 18) == 6
    assert gcd(-4, 6) == 2
    assert gcd(0, 5) == 5
    assert gcd(0, 0) == 0
    assert gcd(7, 13) == 1
""",
        ),
        Entry(
            "lcm",
            "`lcm(a, b) -> int`: the least common multiple of two integers, always non-negative; `lcm(0, x) == 0`.",
            r"""
import math


def lcm(a, b):
    if a == 0 or b == 0:
        return 0
    return abs(a * b) // math.gcd(a, b)
""",
            r"""
    assert lcm(4, 6) == 12
    assert lcm(-4, 6) == 12
    assert lcm(0, 7) == 0
    assert lcm(0, 0) == 0
    assert lcm(5, 5) == 5
""",
        ),
        Entry(
            "round_to",
            "`round_to(value, step) -> float`: the multiple of `step` nearest to `value`, with halves resolved like the built-in `round` (to even). `step` must be positive, otherwise ValueError. `(2.5, 1.0)` -> `2.0`, `(3.5, 1.0)` -> `4.0`, `(7, 5)` -> `5.0`.",
            r"""
def round_to(value, step):
    if step <= 0:
        raise ValueError("step must be positive")
    return round(value / step) * step
""",
            r"""
    assert round_to(2.5, 1.0) == 2.0
    assert round_to(3.5, 1.0) == 4.0
    assert round_to(7, 5) == 5.0
    assert isclose(round_to(0.127, 0.01), 0.13)
    for bad in (0, -1):
        with pytest.raises(ValueError):
            round_to(1.0, bad)
""",
        ),
        Entry(
            "to_base",
            '`to_base(n, base) -> str`: render an integer in `base` with the digits `0-9` then `a-z`; a negative value gets a leading `-`; `to_base(0, 2)` -> `"0"`. `base` must be an integer from 2 to 36; `n` must be an integer (booleans are not accepted); otherwise ValueError. `(255, 16)` -> `"ff"`, `(10, 2)` -> `"1010"`.',
            r"""
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def to_base(n, base):
    if isinstance(n, bool) or not isinstance(n, int):
        raise ValueError("n must be an integer")
    if isinstance(base, bool) or not isinstance(base, int) or not 2 <= base <= 36:
        raise ValueError("base must be from 2 to 36")
    sign = "-" if n < 0 else ""
    n = abs(n)
    out = []
    while True:
        out.append(DIGITS[n % base])
        n //= base
        if n == 0:
            break
    return sign + "".join(reversed(out))
""",
            r"""
    assert to_base(255, 16) == "ff"
    assert to_base(10, 2) == "1010"
    assert to_base(0, 2) == "0"
    assert to_base(-255, 16) == "-ff"
    assert to_base(35, 36) == "z"
    for bad in ((5, 1), (5, 37), (2.5, 2), (5, 2.5)):
        with pytest.raises(ValueError):
            to_base(*bad)
""",
        ),
        Entry(
            "from_base",
            '`from_base(text, base) -> int`: parse a string written in `base` with the digits `0-9` then `a-z` in either case and an optional leading `-`. `base` must be an integer from 2 to 36. Empty digits, a digit that is not valid for the base, or an invalid base -> ValueError. `("ff", 16)` -> `255`, `("1010", 2)` -> `10`.',
            r"""
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def from_base(text, base):
    if isinstance(base, bool) or not isinstance(base, int) or not 2 <= base <= 36:
        raise ValueError("base must be from 2 to 36")
    if not isinstance(text, str):
        raise ValueError("not a string")
    body = text[1:] if text.startswith("-") else text
    if not body or any(ch not in DIGITS[:base] for ch in body.lower()):
        raise ValueError("bad digits")
    value = int(body, base)
    return -value if text.startswith("-") else value
""",
            r"""
    assert from_base("ff", 16) == 255
    assert from_base("1010", 2) == 10
    assert from_base("-ff", 16) == -255
    assert from_base("FF", 16) == 255
    for bad in ("", 16), ("g", 16), ("2", 2), ("1", 1):
        with pytest.raises(ValueError):
            from_base(*bad)
""",
        ),
        Entry(
            "mean",
            "`mean(values) -> float`: the arithmetic mean as a float; an empty list -> ValueError. `[1, 2, 3]` -> `2.0`.",
            r"""
def mean(values):
    values = list(values)
    if not values:
        raise ValueError("empty")
    return sum(values) / len(values)
""",
            r"""
    assert mean([1, 2, 3]) == 2.0
    assert mean([2]) == 2.0
    assert mean([1, 2]) == 1.5
    with pytest.raises(ValueError):
        mean([])
""",
        ),
        Entry(
            "median",
            "`median(values) -> float`: the middle value of the sorted values, or the mean of the two middle values for an even count; always a float. An empty list -> ValueError. `[3, 1, 2]` -> `2.0`, `[4, 1, 3, 2]` -> `2.5`.",
            r"""
def median(values):
    ordered = sorted(values)
    if not ordered:
        raise ValueError("empty")
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2
""",
            r"""
    assert median([3, 1, 2]) == 2.0
    assert median([4, 1, 3, 2]) == 2.5
    assert median([5]) == 5.0
    with pytest.raises(ValueError):
        median([])
""",
        ),
        Entry(
            "stddev",
            "`stddev(values) -> float`: the population standard deviation (divide by the number of values). A single value -> `0.0`; an empty list -> ValueError. `[1, 3]` -> `1.0`.",
            r"""
import math


def stddev(values):
    values = list(values)
    if not values:
        raise ValueError("empty")
    average = sum(values) / len(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) / len(values))
""",
            r"""
    assert isclose(stddev([2, 4, 4, 4, 5, 5, 7, 9]), 2.0)
    assert stddev([3]) == 0.0
    assert stddev([1, 3]) == 1.0
    with pytest.raises(ValueError):
        stddev([])
""",
        ),
        Entry(
            "normalize",
            "`normalize(values) -> list[float]`: scale every value to `0.0..1.0` between the minimum and the maximum. When all values are equal every result is `0.0`. An empty list -> ValueError. `[0, 5, 10]` -> `[0.0, 0.5, 1.0]`.",
            r"""
def normalize(values):
    values = list(values)
    if not values:
        raise ValueError("empty")
    low, high = min(values), max(values)
    if high == low:
        return [0.0] * len(values)
    return [(value - low) / (high - low) for value in values]
""",
            r"""
    assert normalize([0, 5, 10]) == [0.0, 0.5, 1.0]
    assert normalize([3, 3]) == [0.0, 0.0]
    assert normalize([10, 0]) == [1.0, 0.0]
    with pytest.raises(ValueError):
        normalize([])
""",
        ),
        Entry(
            "digit_sum",
            "`digit_sum(n) -> int`: the sum of the decimal digits of the absolute value of an integer. A non-integer (booleans included) -> ValueError. `12345` -> `15`, `-907` -> `16`.",
            r"""
def digit_sum(n):
    if isinstance(n, bool) or not isinstance(n, int):
        raise ValueError("n must be an integer")
    return sum(int(ch) for ch in str(abs(n)))
""",
            r"""
    assert digit_sum(0) == 0
    assert digit_sum(12345) == 15
    assert digit_sum(-907) == 16
    for bad in (1.5, "12", True):
        with pytest.raises(ValueError):
            digit_sum(bad)
""",
        ),
        Entry(
            "collatz_steps",
            "`collatz_steps(n) -> int`: how many steps it takes to reach 1, halving an even value and replacing an odd value with `3n + 1`; `collatz_steps(1) == 0`. `n` must be a positive integer, otherwise ValueError. `3` -> `7`, `27` -> `111`.",
            r"""
def collatz_steps(n):
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError("n must be a positive integer")
    steps = 0
    while n != 1:
        n = n // 2 if n % 2 == 0 else 3 * n + 1
        steps += 1
    return steps
""",
            r"""
    assert collatz_steps(1) == 0
    assert collatz_steps(2) == 1
    assert collatz_steps(3) == 7
    assert collatz_steps(6) == 8
    assert collatz_steps(27) == 111
    for bad in (0, -3, 2.5):
        with pytest.raises(ValueError):
            collatz_steps(bad)
""",
        ),
        Entry(
            "binomial",
            "`binomial(n, k) -> int`: `n` choose `k` for non-negative integers; `0` when `k < 0` or `k > n`. A negative `n` or a non-integer argument (booleans included) -> ValueError. `(5, 2)` -> `10`, `(30, 15)` -> `155117520`.",
            r"""
def binomial(n, k):
    if isinstance(n, bool) or isinstance(k, bool):
        raise ValueError("n and k must be integers")
    if not isinstance(n, int) or not isinstance(k, int) or n < 0:
        raise ValueError("n must be a non-negative integer and k an integer")
    if k < 0 or k > n:
        return 0
    k = min(k, n - k)
    result = 1
    for i in range(1, k + 1):
        result = result * (n - k + i) // i
    return result
""",
            r"""
    assert binomial(5, 2) == 10
    assert binomial(5, 0) == 1
    assert binomial(5, 5) == 1
    assert binomial(5, 6) == 0
    assert binomial(5, -1) == 0
    assert binomial(30, 15) == 155117520
    for bad in ((-1, 0), (2.5, 1), (5, True)):
        with pytest.raises(ValueError):
            binomial(*bad)
""",
        ),
        Entry(
            "lerp",
            "`lerp(a, b, t) -> float`: the linear interpolation `a + (b - a) * t`, as a float. `(0, 10, 0.5)` -> `5.0`.",
            r"""
def lerp(a, b, t):
    return float(a + (b - a) * t)
""",
            r"""
    assert lerp(0, 10, 0.5) == 5.0
    assert lerp(0, 10, 0) == 0.0
    assert lerp(0, 10, 1) == 10.0
    assert lerp(10, 0, 0.25) == 7.5
""",
        ),
        Entry(
            "almost_equal",
            "`almost_equal(a, b, tol=1e-9) -> bool`: True when `abs(a - b) <= tol`. `(0.1 + 0.2, 0.3)` -> True.",
            r"""
def almost_equal(a, b, tol=1e-9):
    return abs(a - b) <= tol
""",
            r"""
    assert almost_equal(0.1 + 0.2, 0.3)
    assert almost_equal(1.0, 1.0)
    assert almost_equal(0, 0.05, 0.1)
    assert not almost_equal(1.0, 1.001)
    assert not almost_equal(0, 0.2, 0.1)
""",
        ),
        Entry(
            "flatten",
            "`flatten(nested) -> list`: flatten arbitrarily nested lists and tuples into one flat list, keeping the order of the leaves; anything that is not a list or a tuple is a leaf, strings included. `[1, [2, [3, [4]], 5], (6,)]` -> `[1, 2, 3, 4, 5, 6]`.",
            r"""
def flatten(nested):
    if isinstance(nested, (list, tuple)):
        out = []
        for item in nested:
            out.extend(flatten(item))
        return out
    return [nested]
""",
            r"""
    assert flatten([1, [2, [3, [4]], 5], (6,)]) == [1, 2, 3, 4, 5, 6]
    assert flatten([]) == []
    assert flatten(["ab", ["c"]]) == ["ab", "c"]
    assert flatten([(1, 2), (3, [4])]) == [1, 2, 3, 4]
""",
        ),
        Entry(
            "dedupe",
            "`dedupe(items) -> list`: drop the duplicates, keeping the first occurrence of each value and the original order. `[3, 1, 3, 2, 1]` -> `[3, 1, 2]`.",
            r"""
def dedupe(items):
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
""",
            r"""
    assert dedupe([3, 1, 3, 2, 1]) == [3, 1, 2]
    assert dedupe([]) == []
    assert dedupe(["a", "a", "b"]) == ["a", "b"]
""",
        ),
        Entry(
            "group_by",
            '`group_by(items, key=None) -> dict`: map each key to the list of the items that have it, in the original order; the default key is the item itself. `(["ax", "by", "az", "bw"], key=lambda s: s[0])` -> `{"a": ["ax", "az"], "b": ["by", "bw"]}`.',
            r"""
def group_by(items, key=None):
    out = {}
    for item in items:
        out.setdefault(item if key is None else key(item), []).append(item)
    return out
""",
            r"""
    assert group_by(["ax", "by", "az", "bw"], key=lambda s: s[0]) == {
        "a": ["ax", "az"],
        "b": ["by", "bw"],
    }
    assert group_by([1, 2, 1]) == {1: [1, 1], 2: [2]}
    assert group_by([]) == {}
""",
        ),
        Entry(
            "partition",
            "`partition(items, predicate) -> tuple[list, list]`: the items for which the predicate is true and those for which it is false, each in the original order. `([1, 2, 3, 4, 5, 6], lambda n: n % 2 == 0)` -> `([2, 4, 6], [1, 3, 5])`.",
            r"""
def partition(items, predicate):
    yes, no = [], []
    for item in items:
        (yes if predicate(item) else no).append(item)
    return yes, no
""",
            r"""
    assert partition([1, 2, 3, 4, 5, 6], lambda n: n % 2 == 0) == ([2, 4, 6], [1, 3, 5])
    assert partition([], lambda n: True) == ([], [])
    assert partition(["a", "b", "b"], lambda s: s == "b") == (["b", "b"], ["a"])
""",
        ),
        Entry(
            "interleave",
            "`interleave(a, b) -> list`: take one item from `a`, then one from `b`, and so on, starting with `a`; when one sequence runs out, append what is left of the other. `([1, 2, 3], [4, 5])` -> `[1, 4, 2, 5, 3]`.",
            r"""
def interleave(a, b):
    a, b = list(a), list(b)
    out = []
    for pair in zip(a, b):
        out.extend(pair)
    longer = a if len(a) > len(b) else b
    out.extend(longer[min(len(a), len(b)) :])
    return out
""",
            r"""
    assert interleave([1, 2, 3], [4, 5]) == [1, 4, 2, 5, 3]
    assert interleave([], [1]) == [1]
    assert interleave([], []) == []
    assert interleave("ab", "cd") == ["a", "c", "b", "d"]
""",
        ),
        Entry(
            "windowed",
            "`windowed(seq, size) -> list[tuple]`: every consecutive window of `size` items, each as a tuple; fewer items than `size` -> `[]`. `size < 1` -> ValueError. `([1, 2, 3, 4], 2)` -> `[(1, 2), (2, 3), (3, 4)]`.",
            r"""
def windowed(seq, size):
    if size < 1:
        raise ValueError("size must be positive")
    seq = list(seq)
    return [tuple(seq[i : i + size]) for i in range(len(seq) - size + 1)]
""",
            r"""
    assert windowed([1, 2, 3, 4], 2) == [(1, 2), (2, 3), (3, 4)]
    assert windowed([1], 2) == []
    assert windowed([1, 2], 1) == [(1,), (2,)]
    with pytest.raises(ValueError):
        windowed([1], 0)
""",
        ),
        Entry(
            "rotate",
            "`rotate(seq, k) -> list`: rotate the sequence `k` positions to the right, a negative `k` rotating to the left; `k` may be any integer and is taken modulo the length. An empty sequence -> `[]`. `([1, 2, 3, 4], 1)` -> `[4, 1, 2, 3]`, `([1, 2, 3, 4], -1)` -> `[2, 3, 4, 1]`.",
            r"""
def rotate(seq, k):
    seq = list(seq)
    if not seq:
        return []
    k %= len(seq)
    return seq[-k:] + seq[:-k] if k else seq[:]
""",
            r"""
    assert rotate([1, 2, 3, 4], 1) == [4, 1, 2, 3]
    assert rotate([1, 2, 3, 4], -1) == [2, 3, 4, 1]
    assert rotate([1, 2, 3], 3) == [1, 2, 3]
    assert rotate([1, 2, 3], 4) == [3, 1, 2]
    assert rotate([], 2) == []
""",
        ),
        Entry(
            "index_of_all",
            '`index_of_all(items, value) -> list[int]`: the positions of every item equal to `value`. `(["a", "b", "a", "c", "a"], "a")` -> `[0, 2, 4]`.',
            r"""
def index_of_all(items, value):
    return [index for index, item in enumerate(items) if item == value]
""",
            r"""
    assert index_of_all(["a", "b", "a", "c", "a"], "a") == [0, 2, 4]
    assert index_of_all([1, 2], 3) == []
    assert index_of_all([], "x") == []
""",
        ),
        Entry(
            "most_common",
            '`most_common(items) -> list[tuple]`: `(item, count)` pairs sorted by count descending and, for equal counts, by item ascending. `["b", "a", "b", "c", "a", "b"]` -> `[("b", 3), ("a", 2), ("c", 1)]`.',
            r"""
from collections import Counter


def most_common(items):
    return sorted(Counter(items).items(), key=lambda pair: (-pair[1], pair[0]))
""",
            r"""
    assert most_common(["b", "a", "b", "c", "a", "b"]) == [("b", 3), ("a", 2), ("c", 1)]
    assert most_common([]) == []
    assert most_common(["z", "y", "z", "y"]) == [("y", 2), ("z", 2)]
""",
        ),
        Entry(
            "pair_up",
            '`pair_up(a, b) -> list[tuple]`: the pairs of corresponding items. Different lengths -> ValueError. `([1, 2, 3], "abc")` -> `[(1, "a"), (2, "b"), (3, "c")]`.',
            r"""
def pair_up(a, b):
    a, b = list(a), list(b)
    if len(a) != len(b):
        raise ValueError("sequences differ in length")
    return list(zip(a, b))
""",
            r"""
    assert pair_up([1, 2, 3], "abc") == [(1, "a"), (2, "b"), (3, "c")]
    assert pair_up([], []) == []
    with pytest.raises(ValueError):
        pair_up([1], [])
""",
        ),
        Entry(
            "count_by",
            '`count_by(items, key=None) -> dict`: count the items per key; the default key is the item itself. `(["ax", "ay", "bx"], key=lambda s: s[0])` -> `{"a": 2, "b": 1}`.',
            r"""
from collections import Counter


def count_by(items, key=None):
    return dict(Counter(items if key is None else [key(item) for item in items]))
""",
            r"""
    assert count_by(["ax", "ay", "bx"], key=lambda s: s[0]) == {"a": 2, "b": 1}
    assert count_by([1, 1, 2]) == {1: 2, 2: 1}
    assert count_by([]) == {}
""",
        ),
        Entry(
            "unique_pairs",
            "`unique_pairs(items) -> list[tuple]`: every unordered pair `(items[i], items[j])` with `i < j`, in the order of `i` and then `j`. `[1, 2, 3]` -> `[(1, 2), (1, 3), (2, 3)]`.",
            r"""
def unique_pairs(items):
    items = list(items)
    return [
        (items[i], items[j]) for i in range(len(items)) for j in range(i + 1, len(items))
    ]
""",
            r"""
    assert unique_pairs([1, 2, 3]) == [(1, 2), (1, 3), (2, 3)]
    assert unique_pairs([1]) == []
    assert unique_pairs([]) == []
""",
        ),
        Entry(
            "binary_search",
            "`binary_search(ordered, target) -> int`: the index of `target` in a list sorted in ascending order, or `-1` when it is absent. `([1, 3, 5, 7], 5)` -> `2`, `([1, 3, 5, 7], 4)` -> `-1`.",
            r"""
from bisect import bisect_left


def binary_search(ordered, target):
    index = bisect_left(ordered, target)
    if index < len(ordered) and ordered[index] == target:
        return index
    return -1
""",
            r"""
    assert binary_search([1, 3, 5, 7], 5) == 2
    assert binary_search([1, 3, 5, 7], 4) == -1
    assert binary_search([], 1) == -1
    assert binary_search([2], 2) == 0
""",
        ),
        Entry(
            "range_overlap",
            "`range_overlap(a, b) -> tuple | None`: the overlap of two closed intervals given as `(lo, hi)`, or `None` when they do not overlap; intervals that only touch share their single common point. Each interval must have `lo <= hi`, otherwise ValueError. `((0, 10), (5, 15))` -> `(5, 10)`, `((0, 4), (4, 8))` -> `(4, 4)`, `((0, 1), (2, 3))` -> `None`.",
            r"""
def range_overlap(a, b):
    for low, high in (a, b):
        if low > high:
            raise ValueError("interval endpoints out of order")
    low, high = max(a[0], b[0]), min(a[1], b[1])
    return None if low > high else (low, high)
""",
            r"""
    assert range_overlap((0, 10), (5, 15)) == (5, 10)
    assert range_overlap((0, 4), (4, 8)) == (4, 4)
    assert range_overlap((0, 1), (2, 3)) is None
    with pytest.raises(ValueError):
        range_overlap((3, 1), (0, 1))
""",
        ),
        Entry(
            "validate_email",
            '`validate_email(text) -> bool`: True for `local@domain` where the local part is 1 to 64 characters from ASCII letters, digits and `._%+-`, does not start or end with a dot and has no two dots in a row; and the domain is 1 to 255 characters made of labels of ASCII letters, digits and hyphens (a label neither starts nor ends with a hyphen) separated by single dots, its last label being at least two letters. Anything else -> False. `"john.doe+tag@example.com"` -> True, `"a@b.co"` -> True, `".a@b.co"` -> False, `"a@b"` -> False.',
            r"""
import re

LOCAL = r"[A-Za-z0-9_%+-]+(?:\.[A-Za-z0-9_%+-]+)*"
LABEL = r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*"
EMAIL = re.compile(rf"^({LOCAL})@({LABEL}(?:\.{LABEL})*)$")


def validate_email(text):
    match = EMAIL.match(text) if isinstance(text, str) else None
    if not match:
        return False
    local, domain = match.group(1), match.group(2)
    if len(local) > 64 or len(domain) > 255:
        return False
    last = domain.rsplit(".", 1)[-1]
    return len(last) >= 2 and last.isalpha()
""",
            r"""
    assert validate_email("john.doe+tag@example.com")
    assert validate_email("a@b.co")
    assert validate_email("x_y%z@mail.example.org")
    for bad in (".a@b.co", "a.@b.co", "a..b@c.co", "a@-b.co", "a@b", "a@b.c", "a b@x.com", "a@b..com", ""):
        assert not validate_email(bad)
""",
        ),
        Entry(
            "leap_year",
            "`leap_year(year) -> bool`: True for a Gregorian leap year: divisible by 4, except that a century (divisible by 100) is a leap year only when it is also divisible by 400.",
            r"""
def leap_year(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
""",
            r"""
    assert leap_year(2000)
    assert leap_year(1600)
    assert leap_year(2024)
    assert not leap_year(1900)
    assert not leap_year(2023)
""",
        ),
        Entry(
            "days_in_month",
            "`days_in_month(year, month) -> int`: the number of days of a Gregorian month, with `month` from 1 to 12; any other month -> ValueError. `(2024, 2)` -> `29`, `(1900, 2)` -> `28`, `(2023, 4)` -> `30`.",
            r"""
LENGTHS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def days_in_month(year, month):
    if not 1 <= month <= 12:
        raise ValueError("month must be from 1 to 12")
    if month == 2 and year % 4 == 0 and (year % 100 != 0 or year % 400 == 0):
        return 29
    return LENGTHS[month - 1]
""",
            r"""
    assert days_in_month(2024, 2) == 29
    assert days_in_month(1900, 2) == 28
    assert days_in_month(2023, 4) == 30
    assert days_in_month(2023, 12) == 31
    for bad in ((2023, 0), (2023, 13)):
        with pytest.raises(ValueError):
            days_in_month(*bad)
""",
        ),
        Entry(
            "is_valid_date",
            "`is_valid_date(year, month, day) -> bool`: True when three integers form a real Gregorian calendar date, with `month` from 1 to 12 and `day` from 1 to the length of that month. Booleans are not valid; anything invalid -> False (not an error). `(2024, 2, 29)` -> True, `(1900, 2, 29)` -> False.",
            r"""
LENGTHS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def is_valid_date(year, month, day):
    values = (year, month, day)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in values):
        return False
    if not 1 <= month <= 12 or day < 1:
        return False
    length = LENGTHS[month - 1]
    if month == 2 and year % 4 == 0 and (year % 100 != 0 or year % 400 == 0):
        length = 29
    return day <= length
""",
            r"""
    assert is_valid_date(2024, 2, 29)
    assert is_valid_date(2023, 1, 1)
    assert not is_valid_date(1900, 2, 29)
    assert not is_valid_date(2023, 4, 31)
    assert not is_valid_date(2023, 13, 1)
    assert not is_valid_date(2023, 1, True)
""",
        ),
        Entry(
            "format_time",
            '`format_time(seconds) -> str`: a non-negative integer number of seconds as `"<h>h<m>m<s>s"` with zero-padded two-digit minutes and seconds; the hours are omitted when zero, and the minutes are omitted when both hours and minutes are zero. `3661` -> `"1h01m01s"`, `65` -> `"01m05s"`, `5` -> `"5s"`, `0` -> `"0s"`. A negative or non-integer value (booleans included) -> ValueError.',
            r"""
def format_time(seconds):
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 0:
        raise ValueError("seconds must be a non-negative integer")
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes:02d}m{secs:02d}s"
    return f"{secs}s"
""",
            r"""
    assert format_time(3661) == "1h01m01s"
    assert format_time(65) == "01m05s"
    assert format_time(5) == "5s"
    assert format_time(0) == "0s"
    assert format_time(3600) == "1h00m00s"
    for bad in (-1, 2.5, True):
        with pytest.raises(ValueError):
            format_time(bad)
""",
        ),
        Entry(
            "parse_clock",
            '`parse_clock(text) -> int`: parse `"hh:mm:ss"` or `"mm:ss"` into seconds: every field is exactly two digits, minutes and seconds are below 60, hours are at most 99, and surrounding whitespace is ignored. Anything else -> ValueError. `"01:02:03"` -> `3723`, `"02:03"` -> `123`.',
            r"""
import re

CLOCK = re.compile(r"^(?:(\d{2}):)?(\d{2}):(\d{2})$")


def parse_clock(text):
    match = CLOCK.match(text.strip()) if isinstance(text, str) else None
    if not match:
        raise ValueError("malformed time")
    hours, minutes, seconds = (int(part) if part else 0 for part in match.groups())
    if minutes > 59 or seconds > 59:
        raise ValueError("field out of range")
    return hours * 3600 + minutes * 60 + seconds
""",
            r"""
    assert parse_clock("01:02:03") == 3723
    assert parse_clock("02:03") == 123
    assert parse_clock(" 00:00 ") == 0
    for bad in ("1:02", "00:60", "01:02:03:04", "ab:cd", ""):
        with pytest.raises(ValueError):
            parse_clock(bad)
""",
        ),
        Entry(
            "isbn10_valid",
            '`isbn10_valid(text) -> bool`: True for a valid ISBN-10: nine digits and a check digit that is a digit or an `X`, in either case, with optional hyphens or spaces between the characters. The check digit makes `(sum of digit_i * (10 - i) for i = 0..9) % 11 == 0`, where `X` counts as 10. Anything else -> False. `"0-306-40615-2"` -> True, `"043942089X"` -> True, `"0306406151"` -> False.',
            r"""
def isbn10_valid(text):
    if not isinstance(text, str):
        return False
    body = text.replace("-", "").replace(" ", "")
    if len(body) != 10:
        return False
    total = 0
    for index, ch in enumerate(body):
        if ch.isdigit():
            value = int(ch)
        elif ch.upper() == "X" and index == 9:
            value = 10
        else:
            return False
        total += value * (10 - index)
    return total % 11 == 0
""",
            r"""
    assert isbn10_valid("0306406152")
    assert isbn10_valid("0-306-40615-2")
    assert isbn10_valid("043942089X")
    assert isbn10_valid("043942089x")
    for bad in ("0306406151", "030640615", "03064061521", "030640615A", ""):
        assert not isbn10_valid(bad)
""",
        ),
        Entry(
            "luhn_valid",
            '`luhn_valid(text) -> bool`: True when the digits of `text` pass the Luhn checksum (from the rightmost digit, double every second digit and subtract 9 when the result is above 9; the sum must end in 0) and there are at least two digits. Spaces and hyphens are ignored; any other character, or too few digits, -> False. `"79927398713"` -> True, `"4532 0151 1283 0366"` -> True, `"4532015112830367"` -> False.',
            r"""
def luhn_valid(text):
    if not isinstance(text, str):
        return False
    if any(not (ch.isdigit() and ch.isascii() or ch in " -") for ch in text):
        return False
    digits = [int(ch) for ch in text if ch.isdigit()]
    if len(digits) < 2:
        return False
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0
""",
            r"""
    assert luhn_valid("4532015112830366")
    assert luhn_valid("4532 0151 1283 0366")
    assert luhn_valid("79927398713")
    for bad in ("4532015112830367", "123", "12a", "", "4"):
        assert not luhn_valid(bad)
""",
        ),
        Entry(
            "caesar",
            '`caesar(text, shift) -> str`: shift every ASCII letter by `shift` positions with wrapping and keep its case; every other character is unchanged. A negative shift goes backwards. `("abcXYZ", 3)` -> `"defABC"`, `("abc", -1)` -> `"zab"`.',
            r"""
def caesar(text, shift):
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - ord("a") + shift) % 26 + ord("a")))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - ord("A") + shift) % 26 + ord("A")))
        else:
            out.append(ch)
    return "".join(out)
""",
            r"""
    assert caesar("abcXYZ", 3) == "defABC"
    assert caesar("abc", -1) == "zab"
    assert caesar("a-b!", 1) == "b-c!"
    assert caesar("ab", 0) == "ab"
    assert caesar("xyz", 53) == "yza"
""",
        ),
        Entry(
            "rot13",
            '`rot13(text) -> str`: shift every ASCII letter by 13 positions, keeping its case; every other character is unchanged. `"Hello"` -> `"Uryyb"`, `"abc123"` -> `"nop123"`.',
            r"""
def rot13(text):
    out = []
    for ch in text:
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - ord("a") + 13) % 26 + ord("a")))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - ord("A") + 13) % 26 + ord("A")))
        else:
            out.append(ch)
    return "".join(out)
""",
            r"""
    assert rot13("Hello") == "Uryyb"
    assert rot13("") == ""
    assert rot13("abc123") == "nop123"
    assert rot13(rot13("Attack at dawn!")) == "Attack at dawn!"
""",
        ),
        Entry(
            "mask_card",
            '`mask_card(number) -> str`: mask a card number written with digits and single spaces: every digit except the last four becomes `*`, and the spaces stay where they are. The number must have 12 to 19 digits; any other character, two spaces in a row, a leading or trailing space, or a wrong number of digits -> ValueError. `"4111 1111 1111 1111"` -> `"**** **** **** 1111"`.',
            r"""
def mask_card(number):
    if not isinstance(number, str):
        raise ValueError("not a card number")
    if "  " in number or number != number.strip():
        raise ValueError("bad spacing")
    if any(not (ch.isascii() and ch.isdigit() or ch == " ") for ch in number):
        raise ValueError("bad character")
    digits = [ch for ch in number if ch.isdigit()]
    if not 12 <= len(digits) <= 19:
        raise ValueError("wrong number of digits")
    hidden = len(digits) - 4
    out = []
    for ch in number:
        if ch != " " and hidden > 0:
            out.append("*")
            hidden -= 1
        else:
            out.append(ch)
    return "".join(out)
""",
            r"""
    assert mask_card("4111111111111111") == "************1111"
    assert mask_card("4111 1111 1111 1111") == "**** **** **** 1111"
    assert mask_card("411111111111") == "********1111"
    for bad in ("41111111111111111111", "411-1111-1111-1111", "4111  1111 1111 1111", "4111111111"):
        with pytest.raises(ValueError):
            mask_card(bad)
""",
        ),
        Entry(
            "parse_csv_row",
            '`parse_csv_row(line) -> list[str]`: parse one row of comma-separated values. A field may be quoted with double quotes, and inside the quotes a comma, a newline, or a doubled quote (`""`, meaning one quote) is part of the field; an unquoted field is taken as it is, whitespace included. After a closing quote only a comma or the end of the line may follow. An unterminated quote, a quote inside an unquoted field, or a character after a closing quote -> ValueError; an empty line is one empty field. `"a,b,c"` -> `["a", "b", "c"]`, `""a,b","c""d",e"` -> `["a,b", "c"d", "e"]`.',
            r"""
def parse_csv_row(line):
    if not isinstance(line, str):
        raise ValueError("not a string")
    fields, current = [], []
    state = "start"  # start of a field, inside quotes, after a closing quote, or plain
    for ch in line:
        if state == "start":
            if ch == '"':
                state = "quoted"
            elif ch == ",":
                fields.append("")
            else:
                current.append(ch)
                state = "plain"
        elif state == "quoted":
            if ch == '"':
                state = "closed"
            else:
                current.append(ch)
        elif state == "closed":
            if ch == ",":
                fields.append("".join(current))
                current, state = [], "start"
            elif ch == '"':
                current.append('"')
                state = "quoted"
            else:
                raise ValueError("text after a closing quote")
        elif ch == ",":
            fields.append("".join(current))
            current, state = [], "start"
        elif ch == '"':
            raise ValueError("quote inside an unquoted field")
        else:
            current.append(ch)
    if state == "quoted":
        raise ValueError("unterminated quote")
    fields.append("".join(current))
    return fields
""",
            r"""
    assert parse_csv_row("a,b,c") == ["a", "b", "c"]
    assert parse_csv_row('"a,b","c""d",e') == ['a,b', 'c"d', 'e']
    assert parse_csv_row("") == [""]
    assert parse_csv_row(" ") == [" "]
    assert parse_csv_row('"x"') == ["x"]
    assert parse_csv_row('"a\nb",c') == ["a\nb", "c"]
    assert parse_csv_row("a,,b") == ["a", "", "b"]
    for bad in ('"abc', 'a"b', '"a"x'):
        with pytest.raises(ValueError):
            parse_csv_row(bad)
""",
        ),
        Entry(
            "render",
            '`render(template, values) -> str`: replace every `{name}` by `str(values[name])`, where the name is one or more ASCII letters, digits or underscores. `{{` is a literal `{` and `}}` is a literal `}`. A placeholder with an empty or invalid name, a name missing from `values`, an unclosed `{`, or a single `}` -> ValueError. The replacement text is not scanned again. `("Hi {n}!", {"n": 7})` -> `"Hi 7!"`, `("{{x}}", {})` -> `"{x}"`.',
            r"""
import re

NAME = re.compile(r"[A-Za-z0-9_]+")


def render(template, values):
    out, index, end = [], 0, len(template)
    while index < end:
        ch = template[index]
        if ch == "{":
            if index + 1 < end and template[index + 1] == "{":
                out.append("{")
                index += 2
                continue
            closing = template.find("}", index + 1)
            if closing < 0:
                raise ValueError("unclosed placeholder")
            name = template[index + 1 : closing]
            if not NAME.fullmatch(name):
                raise ValueError("bad placeholder")
            if name not in values:
                raise ValueError("missing value")
            out.append(str(values[name]))
            index = closing + 1
            continue
        if ch == "}":
            if index + 1 < end and template[index + 1] == "}":
                out.append("}")
                index += 2
                continue
            raise ValueError("lone closing brace")
        out.append(ch)
        index += 1
    return "".join(out)
""",
            r"""
    assert render("Hi {n}!", {"n": 7}) == "Hi 7!"
    assert render("{{x}}", {}) == "{x}"
    assert render("{a}{b}", {"a": 1, "b": 2}) == "12"
    assert render("", {}) == ""
    assert render("{a}", {"a": [1, 2]}) == "[1, 2]"
    for bad in (("{a}", {}), ("{a", {}), ("}", {}), ("{a b}", {"a b": 1})):
        with pytest.raises(ValueError):
            render(*bad)
""",
        ),
        Entry(
            "balanced",
            '`balanced(text) -> bool`: True when the brackets `()`, `[]` and `{}` in the text are balanced and correctly nested; every other character is ignored. `"([])"` -> True, `"([)]"` -> False, `""` -> True.',
            r"""
PAIRS = {")": "(", "]": "[", "}": "{"}


def balanced(text):
    stack = []
    for ch in text:
        if ch in "([{":
            stack.append(ch)
        elif ch in PAIRS:
            if not stack or stack.pop() != PAIRS[ch]:
                return False
    return not stack
""",
            r"""
    assert balanced("([])")
    assert balanced("")
    assert balanced("a{b[c](d)}")
    assert not balanced("([)]")
    assert not balanced("(")
    assert not balanced(")")
""",
        ),
    ]


BANK = _entries()

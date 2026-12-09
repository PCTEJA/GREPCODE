"""Physical source lines, with the original newline bytes intact."""
import re


_NEWLINE = re.compile(r"\r\n|\n|\r")


def source_lines(text):
    if "\r" not in text:
        lines = text.split("\n")
        if lines[-1]:
            return [line + "\n" for line in lines[:-1]] + lines[-1:]
        return [line + "\n" for line in lines[:-1]]
    lines = []
    start = 0
    for newline in _NEWLINE.finditer(text):
        end = newline.end()
        lines.append(text[start:end])
        start = end
    if start < len(text):
        lines.append(text[start:])
    return lines

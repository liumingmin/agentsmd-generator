"""Read Markdown link destinations without changing labels or code examples.

Supports inline/image links and full, collapsed and shortcut reference links.
All offsets refer to the original text; rewrites touch destination spans only.
"""
from dataclasses import dataclass, replace
import html
import re


LIST_ITEM = re.compile(r'^[ \t>]*(?:[-+*]|\d+[.)])[ \t]+')
LIST_PREFIX = re.compile(r'^ {0,3}([-+*]|\d{1,9}[.)])( +|$)')
QUOTE_PREFIX = re.compile(r'^ {0,3}> ?')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
THEMATIC_BREAK = re.compile(r' {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})')
SETEXT = re.compile(r' {0,3}(?:-+|=+) *')
TABLE_PIPE = re.compile(r'(?<!\\)\|')
TABLE_ALIGNMENT = re.compile(r':?-+:?')
BLOCK_START = re.compile(r'^ {0,3}#{1,6}(?: |$)')
ATX = re.compile(r' {0,3}(#{1,6})(?=[ \t]|$)[ \t]*(.*)')
COMMENT_START = re.compile(r'^ {0,3}<!--')
SPECIAL_HTML = re.compile(r'<(?:\?|!\[CDATA\[|![a-zA-Z])')
AUTOLINK = re.compile(
    r"<(?:[a-zA-Z][a-zA-Z0-9+.-]{1,31}:[^\x00-\x20<>]*|"
    r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*)>")
# Keep commas and semicolons in query values unless they introduce Chinese prose.
BARE_URL = re.compile(r'(?<![a-zA-Z0-9_./-])_{0,3}(?:[a-zA-Z][a-zA-Z0-9+.-]*://|www\.)'
                      r'(?:[^\s<>，。；、！？：（）【】「」“”,;]|[,;](?![\u3400-\u9fff]))+', re.I)
BLANK_LINE = re.compile(r'\n[ \t\r]*\n')
HTML_ATTRIBUTE = re.compile(
    r"""[ \t\r\n]+[A-Za-z_:][A-Za-z0-9_.:-]*(?:[ \t\r\n]*=[ \t\r\n]*(?:[^ \t\r\n"'=<>`]+|"[^"]*"|'[^']*'))?""")
HTML_TAG = re.compile(
    rf'<(?P<closing>/)?(?P<name>[A-Za-z][A-Za-z0-9-]*)'
    rf'(?(closing)[ \t\r\n]*|(?P<attrs>(?:{HTML_ATTRIBUTE.pattern})*)[ \t\r\n]*/?)>')
HTML_TOKEN = re.compile(r'<!--|' + SPECIAL_HTML.pattern + '|' + HTML_TAG.pattern)
MANAGEMENT_COMMENT = re.compile(r'<!--\s*agentsmd:')
RAW_TEXT_END = {name: re.compile(r'</' + name + r'\s*>', re.I)
                for name in ('script', 'style', 'textarea', 'title', 'iframe', 'noembed', 'noframes', 'xmp')}
VOID_TAGS = set('area base br col embed hr img input link meta param source track wbr'.split())
# HTML can reconstruct active formatting across a paragraph break.
FORMATTING_TAGS = set('b big code em font i nobr s small strike strong tt u'.split())
TABLE_LEVEL = {'table': 0, 'caption': 1, 'thead': 1, 'tbody': 1, 'tfoot': 1, 'tr': 2}
CELL_TAGS = {'td', 'th', 'caption'}
RAW_TAG = re.compile(r' {0,3}<(pre|script|style|textarea)(?=[ >]|$)', re.I)
BLOCK_TAG = re.compile(
    r' {0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|'
    r'details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|'
    r'header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|'
    r'search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul)(?=[ >]|/>|$)', re.I)


@dataclass(frozen=True)
class Link:
    label: str
    target: str
    start: int
    end: int
    destination_start: int
    destination_end: int
    image: bool = False


def normalize_newlines(text):
    """Give in-memory validation the same newlines as Path.read_text()."""
    return text.replace('\r\n', '\n').replace('\r', '\n')


def blank(output, start, end, fill=' '):
    output[start:end] = ['\n' if c == '\n' else fill for c in output[start:end]]


# Preserve original offsets without turning a removed delimiter into a word
# separator in a heading. Ordinary prose still uses space-padded masks.
MARKUP = '\x00'


def hide_inline(output, start, end):
    blank(output, start, end, MARKUP)


def escaped(text, i):
    count = 0; i -= 1
    while i >= 0 and text[i] == '\\': count += 1; i -= 1
    return bool(count % 2)


@dataclass(frozen=True)
class TableRow:
    """Cell offsets are relative to the original line, before any inline masking."""
    kind: str
    cells: tuple[tuple[int, int], ...]
    overflow: int | None = None
    cell_text: tuple[str, ...] = ()


@dataclass(frozen=True)
class Block:
    start: int
    end: int
    kind: str
    items: tuple[int, ...] = ()  # Offsets of the enclosing list items, outermost first.
    definition: tuple[str, int, int] | None = None
    continuation: bool = False
    prefix: int = 0  # Original characters to skip before the line's active content.
    table: TableRow | None = None


def strip_containers(content, containers):
    """Return the common container depth and the remaining expanded line."""
    for depth, (indent, _) in enumerate(containers):
        if indent is None:
            quote = QUOTE_PREFIX.match(content)
            if not quote:
                return depth, content
            content = content[quote.end():]
        elif not content.strip() or content.startswith(' ' * indent):
            content = content[indent:]
        else:
            return depth, content
    return len(containers), content


def quote_prefix_end(raw, quotes):
    """Locate matched quote markers without changing tab or destination offsets."""
    prefix = 0
    for _ in range(quotes):
        prefix = raw.index('>', prefix) + 1
    return prefix


def block_boundary(content):
    """A plain continuation may omit its list indentation or quote prefix."""
    return (not content.strip() or QUOTE_PREFIX.match(content) or LIST_PREFIX.match(content)
            or BLOCK_START.match(content) or FENCE.match(content) or THEMATIC_BREAK.fullmatch(content)
            or COMMENT_START.match(content) or BLOCK_TAG.match(content) or RAW_TAG.match(content)
            or (not content.startswith('    ') and SPECIAL_HTML.match(content.lstrip(' '))))


def special_html_end(opener):
    """Processing instructions, CDATA and declarations have distinct terminators."""
    return {'<!--': '-->', '<?': '?>', '<![CDATA[': ']]>'}.get(opener[0], '>')


def html_literal_end(source, tag, limit):
    """An HTML literal can outlive the Markdown block containing its opener."""
    if not tag['name']:
        token = special_html_end(tag)
        close = source.find(token, tag.end(), limit)
        return close + len(token) if close >= 0 else limit
    stop = RAW_TEXT_END.get(tag['name'].casefold())
    if stop and not tag['closing']:
        closing = stop.search(source, tag.end(), limit)
        return closing.end() if closing else limit
    return None


def preformatted_end(source, pos, limit):
    """Find the matching </pre> in rendered markup, ignoring comments and attributes."""
    depth = 1
    while tag := HTML_TOKEN.search(source, pos, limit):
        pos = html_literal_end(source, tag, limit) or tag.end()
        if tag['name'] and tag['name'].casefold() == 'pre':
            depth += -1 if tag['closing'] else 1
            if not depth:
                return pos
    return None


def pre_container(lines, index, containers):
    """Keep full multiline HTML tokens, excluding quote prefixes and sibling items."""
    quotes = sum(indent is None for indent, _ in containers)
    parts = [lines[index]]
    for i in range(index + 1, len(lines)):
        raw = lines[i]
        depth, _ = strip_containers(raw.rstrip('\r\n').expandtabs(4), containers)
        if depth < len(containers):
            break
        prefix = quote_prefix_end(raw, quotes)
        parts.append(' ' * prefix + raw[prefix:])
    return ''.join(parts)


def cell_spans(row):
    """Split at unescaped pipes, excluding the optional outer borders."""
    edges = [-1, *(match.start() for match in TABLE_PIPE.finditer(row)), len(row)]
    spans = [(a + 1, b) for a, b in zip(edges, edges[1:])]
    if len(edges) > 2:
        if not row[edges[-2] + 1:].strip():
            spans.pop()
        if not row[:edges[1]].strip():
            spans.pop(0)
    return spans


def table_width(header, delimiter):
    """A GFM header and its alignment row must have matching cell counts."""
    if not TABLE_PIPE.search(header) or delimiter.startswith('    ') or LIST_PREFIX.match(delimiter):
        return 0
    cells = cell_spans(delimiter)
    if len(cells) != len(cell_spans(header)) or not all(
            TABLE_ALIGNMENT.fullmatch(delimiter[a:b].strip()) for a, b in cells):
        return 0
    return len(cells)


def table_start(lines, index, content, containers):
    """Recognize the same table interruption in paragraphs and reference definitions."""
    if '|' not in content or content.startswith('    ') or index + 1 >= len(lines):
        return None
    depth, delimiter = strip_containers(lines[index + 1].rstrip('\r\n').expandtabs(4), containers)
    width = table_width(content, delimiter)
    return (width, delimiter) if depth == len(containers) and width else None


def prefix_length(raw, columns):
    """Translate expanded container indentation back to original offsets."""
    prefix = column = 0
    while column < columns:
        column += 4 - column % 4 if raw[prefix] == '\t' else 1
        prefix += 1
    return prefix


def table_rows(lines, index, start, content, containers, items):
    """A table interrupts paragraphs. Its body ends before another block."""
    header = table_start(lines, index, content, containers)
    if not header:
        return
    width, delimiter = header
    for n in range(index, len(lines)):
        raw = lines[n]
        expanded = raw.rstrip('\r\n').expandtabs(4)
        if n == index:
            value = content
        elif n == index + 1:
            value = delimiter
        else:
            depth, value = strip_containers(expanded, containers)
            if depth != len(containers) or value.startswith('    ') or block_boundary(value):
                break
        # Only the container prefix was measured in expanded columns. All
        # following offsets, including escaped pipes, refer to the raw line.
        prefix = prefix_length(raw, len(expanded) - len(value))
        end = start + len(raw)
        kind = 'header' if n == index else 'delimiter' if n == index + 1 else 'body'
        spans = cell_spans(raw[prefix:].rstrip('\r\n'))
        cells = tuple((prefix + a, prefix + b) for a, b in spans[:width])
        overflow = prefix + spans[width][0] if len(spans) > width else None
        labels = tuple(raw[a:b] for a, b in cells) if kind == 'header' else ()
        yield Block(start, end, 'table', items, prefix=prefix, table=TableRow(kind, cells, overflow, labels))
        start = end


class ListLayout:
    """Track sibling groups until later blank lines have determined tightness."""

    def __init__(self):
        self.previous = ()
        self.gap = False
        self.groups = {}
        self.loose = set()
        self.paragraphs = {}
        self.lead = None

    def observe(self, containers, markers, start, blank_line, after_empty_item):
        # Include depth in the key: "- - text" opens two items at one offset.
        # An empty ">" line belongs to the quote. Only blanks at the list
        # level can separate its children (including lists inside a quote).
        # An empty item's content container has already ended, but the next
        # marker may still be its sibling. Preserve the group across the gap.
        if blank_line and not markers and (after_empty_item or not containers or containers[-1][0] is not None):
            self.gap = True
            return
        depth = 0
        for before, now in zip(self.previous, containers):
            if before != now:
                break
            depth += 1
        # A blank between direct children loosens this list. A gap between
        # siblings instead belongs to their group, never to its parent list.
        separated = None
        if depth and containers[depth - 1][0] is not None:
            separated = self.groups[depth - 1, containers[depth - 1][1]]
        for level, marker in markers.items():
            group = level, start, marker
            if level == depth and level < len(self.previous):
                previous = self.groups.get((level, self.previous[level][1]))
                if previous and previous[2] == marker:
                    group = separated = previous
            self.groups[level, start] = group
        if self.gap and separated is not None:
            self.loose.add(separated)
        self.gap = False
        self.previous = tuple(containers)
        if containers and containers[-1][0] is not None:
            self.paragraphs[start] = self.groups[len(containers) - 1, containers[-1][1]]

    def tight(self, start):
        return start in self.paragraphs and self.paragraphs[start] not in self.loose

    def record_list_span(self, block, spans):
        """Pair a list with its preceding text in the same parent container."""
        if block.kind == 'boundary':
            return
        path = self.previous
        for level, (indent, opened) in enumerate(path):
            if indent is None:
                continue
            _, first, _ = self.groups[level, opened]
            if first in spans:
                # Siblings, continuations and nested blocks extend the same list.
                spans[first] = spans[first][0], block.end
            elif first == block.start and self.lead and self.lead[0] == path[:level]:
                spans[first] = self.lead[1], block.end
        # A Setext underline belongs to the preceding title text.
        if block.kind != 'setext':
            self.lead = (path, block) if block.kind in ('text', 'atx') else None


def document_blocks(text, *, container_spans=None, list_layout=None):
    """Resolve containers, definitions and paragraph interruptions in a single pass."""
    containers, fence, html_end = [], None, None
    paragraph = empty_item = False
    lines = text.splitlines(keepends=True)
    pre_sources = {0: (0, text)}
    end = consumed = pre_end = 0
    for index, line in enumerate(lines):
        start, end = end, end + len(line)
        if start < consumed:
            continue
        expanded = line.rstrip('\r\n').expandtabs(4)
        markers = {}
        depth, content = strip_containers(expanded, containers)
        # A blank second line ends an item whose marker had no content.
        # An enclosing list or quote can still own the following paragraph.
        after_empty_item = empty_item and depth == len(containers) and not content.strip()
        if after_empty_item:
            depth -= 1
        empty_item = False
        if depth < len(containers) and (not paragraph or block_boundary(content)):
            if container_spans is not None:
                container_spans.extend((opened, start) for _, opened in containers[depth:])
            for level in range(depth + 1, len(containers) + 1):
                pre_sources.pop(level, None)
            del containers[depth:]
            fence, html_end, paragraph = None, None, False
        if html_end == '' and not content.strip():
            html_end = None
        if not fence and html_end is None:
            while content:
                quote = QUOTE_PREFIX.match(content)
                if quote:
                    paragraph = False
                    containers.append((None, start))
                    content = content[quote.end():]
                    continue
                # A spaced rule takes precedence over a series of list markers.
                if THEMATIC_BREAK.fullmatch(content) or (paragraph and SETEXT.fullmatch(content)):
                    break
                item = LIST_PREFIX.match(content)
                if not item:
                    break
                # Only a nonempty item starting at 1 can interrupt a paragraph
                # with an ordered list. A sibling item already exited its predecessor.
                if paragraph and (not content[item.end():] or
                                  (item[1][0].isdigit() and int(item[1][:-1]) != 1)):
                    break
                # Five spaces after the marker start an indented code block.
                empty_item = not content[item.end():]
                padding = 1 if empty_item else len(item[2])
                indent = item.start(2) + (padding if 1 <= padding <= 4 else 1)
                paragraph = False
                markers[len(containers)] = item[1][-1]
                containers.append((indent, start))
                content = content[indent:]
        items = tuple(offset for indent, offset in containers if indent is not None)
        if list_layout is not None:
            list_layout.observe(containers, markers, start, not (content.strip() or fence or html_end), after_empty_item)
        marker = FENCE.match(content)
        # Raw elements run through their closing tag. Other block-level HTML
        # ends at an empty line, after which Markdown parsing resumes.
        if not fence and html_end is None:
            raw_tag = RAW_TAG.match(content)
            if COMMENT_START.match(content):
                html_end = '-->'
            elif not content.startswith('    ') and (special := SPECIAL_HTML.match(content.lstrip(' '))):
                html_end = special_html_end(special)
            elif raw_tag:
                html_end = '</' + raw_tag[1].lower() + '>'
                if html_end == '</pre>':
                    # Reuse the aligned HTML stream for repeated examples in
                    # one container. Never match a later sibling's closing tag.
                    level = len(containers)
                    base, source = pre_sources.get(level, (0, ''))
                    # Lazy paragraph continuations can interrupt this stream
                    # without ending the enclosing Markdown list or quote.
                    if start >= base + len(source):
                        base, source = pre_sources[level] = start, pre_container(lines, index, containers)
                    opening = HTML_TAG.match(source, text.index('<', start, end) - base)
                    close = preformatted_end(source, opening.end(), len(source)) if opening else None
                    pre_end = base + (close or len(source))
            elif BLOCK_TAG.match(content) or (
                    not paragraph and not content.startswith('    ') and HTML_TAG.fullmatch(content.strip())):
                html_end = ''
        kind, prefix = 'code', 0
        if html_end is not None:
            kind = 'comment' if html_end == '-->' else ('raw' if html_end else 'html')
            if html_end == '</pre>':
                # Tags in a preformatted example have no effect on the guide.
                # Its closing line may still contain real HTML after </pre>.
                prefix = min(pre_end, end) - start
                if end >= pre_end:
                    html_end = None
            elif html_end and html_end in content.lower():
                html_end = None
        elif fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker and (marker[1][0] == '~' or '`' not in marker[2]):
            fence = marker[1]
        elif paragraph and depth == len(containers) and SETEXT.fullmatch(content):
            kind = 'setext'
        elif THEMATIC_BREAK.fullmatch(content):
            kind = 'divider'
        elif BLOCK_START.match(content):
            kind = 'atx'
        elif not content.strip():
            kind = 'boundary'
        else:
            kind = 'code' if not paragraph and content.startswith('    ') else 'text'
            if kind == 'text' and '|' in content and (not paragraph or depth == len(containers)):
                for row in table_rows(lines, index, start, content, containers, items):
                    yield row
                    consumed = row.end
                if consumed > start:
                    paragraph = False
                    continue
            if not paragraph and kind == 'text' and content.lstrip().startswith('['):
                definition = reference_block(lines, index, start, containers, items)
                if definition:
                    consumed = definition.end
                    yield definition
                    continue
        continuation = paragraph and kind == 'text'
        if kind == 'text':
            # Only the prefixes actually consumed on this line count, including
            # nested containers and lazy continuations without quote markers.
            prefix = prefix_length(line, len(expanded) - len(content))
        elif kind in ('html', 'comment', 'raw'):
            quotes = sum(indent is None for indent, _ in containers)
            prefix = max(prefix, quote_prefix_end(line, quotes))
        yield Block(start, end, kind, items, continuation=continuation, prefix=prefix)
        paragraph = kind == 'text'
    if container_spans is not None:
        container_spans.extend((opened, len(text)) for _, opened in containers)


def without_fences(text):
    """Keep line numbers and inline syntax for legacy field and statistics checks."""
    return ''.join('\n' if code else line for line, code in block_lines(text))


@dataclass(frozen=True)
class Heading:
    """Original block and title spans. Container headings do not split the guide."""
    start: int
    end: int
    level: int
    title_start: int
    title_end: int


def marker_parts(marker):
    return marker[4:-3].strip().removeprefix('agentsmd:').split()


def managed_region(markers, name, *, table_cells=()):
    """Validate the original marker order before hiding or replacing a region."""
    start = closing = end = None
    depth = 0
    for pos, marker in markers:
        parts = marker_parts(marker)
        if not parts:
            continue
        tag = parts[0]
        if tag in (name, 'end' + name) and len(parts) != 1:
            raise ValueError(f'invalid managed {name} marker')
        if tag == name:
            if start is not None or end is not None:
                raise ValueError(f'unbalanced/duplicate managed {name} block')
            if depth:
                raise ValueError(f'{name} overlaps claim')
            start = pos
        elif tag == 'end' + name:
            if start is None or end is not None:
                raise ValueError(f'unbalanced/duplicate managed {name} block')
            closing, end = pos, pos + len(marker)
        elif tag in ('claim', 'endclaim'):
            if start is not None and end is None:
                raise ValueError(f'{name} overlaps claim')
            depth = depth + 1 if tag == 'claim' else max(0, depth - 1)
    if start is None:
        return None
    if end is None:
        raise ValueError(f'unbalanced/duplicate managed {name} block')
    # Statistics tables inside a region are expected. A delimiter in a
    # cell would split its row when the multiline navigation is inserted.
    if any(a <= start < b or a <= closing < b for a, b in table_cells):
        raise ValueError(f'{name} marker inside Markdown table')
    return start, end


@dataclass(frozen=True)
class Document:
    source: str  # Aligned with the original, including literal destinations and titles.
    inline: str
    paragraphs: list[tuple[int, int]]
    cell_starts: set[int]
    definitions: dict[str, tuple[int, int, str]]
    markers: list[tuple[int, str]]

    @property
    def visible(self):
        return self.inline.replace(MARKUP, ' ')

    def with_markers(self, text):
        """Restore only parsed management comments, never lookalikes in examples."""
        output = list(text.replace('<!--', '    '))
        for start, marker in self.markers:
            output[start:start + len(marker)] = marker
        return ''.join(output)

    def managed_span(self, name):
        """Return the sole ordered pair's original span, including both comments."""
        cells = (span for span in self.paragraphs if span[0] in self.cell_starts)
        return managed_region(self.markers, name, table_cells=cells)


def record_body_spans(text, block, paragraphs, spans):
    """Collect paragraph text and table data cells without their container syntax."""
    if block.kind == 'text':
        start = block.start + block.prefix
        if block.items and block.items[-1] == block.start:
            # A task marker belongs to the list item, including its check mark.
            if text[start:start + 3] in ('[ ]', '[x]', '[X]') and text[start + 3:start + 4].isspace():
                start += 3
        spans.append((start, block.end))
    elif block.kind == 'setext':
        # The preceding paragraph just became a heading.
        while spans and spans[-1][0] >= paragraphs[-1][0]:
            spans.pop()
    elif block.table and block.table.kind == 'body':
        spans.extend((block.start + a, block.start + b) for a, b in block.table.cells)


def parse_document(text, keep_comments=False, inline_names=(), *, list_items=None, dividers=None, headings=None,
                   references=None, tables=None, code_spans=None, autolinks=None, list_spans=None, body_spans=None):
    output = list(text)
    paragraphs, definitions = [], {}
    markup_spans, prefixes, containers = [], [], []
    cell_starts = set()
    layout = ListLayout()
    for block in document_blocks(text, container_spans=containers, list_layout=layout):
        if body_spans is not None:
            record_body_spans(text, block, paragraphs, body_spans)
        if list_spans is not None:
            layout.record_list_span(block, list_spans)
        # The renderer closes an ATX or Setext heading even inside a tight
        # list. An ordinary element opened in its title cannot outlive it.
        if block.kind == 'setext':
            containers.append(paragraphs[-1])
            layout.paragraphs.pop(paragraphs[-1][0], None)
        elif block.kind == 'atx':
            containers.append((block.start, block.end))
        if block.kind != 'text':
            layout.paragraphs.pop(block.start, None)
        if block.prefix and not block.table:
            prefixes.append((block.start, block.start + block.prefix))
        if list_items is not None and block.items:
            list_items[block.start] = block.items
        if dividers is not None and block.kind == 'divider':
            dividers.add(block.start)
        if headings is not None and block.kind in ('atx', 'setext'):
            line = text[block.start:block.end].rstrip('\r\n')
            if block.kind == 'setext':
                # The underline belongs to the heading, not its section body.
                begin, end = paragraphs[-1]
                level = 1 if line.strip().startswith('=') else 2
                if block.items or not SETEXT.fullmatch(line.expandtabs(4)):
                    level = 0
                headings.append(Heading(begin, block.end, level, begin, end))
            elif not block.items and (match := ATX.fullmatch(line)):
                title = re.sub(r'[ \t]+#+[ \t]*$', '', match[2])
                begin = block.start + match.start(2)
                headings.append(Heading(block.start, block.end, len(match[1]), begin, begin + len(title)))
            else:
                # Container headings are neither prose nor guide sections.
                # Still scan them for links, just like container Setext headings.
                headings.append(Heading(block.start, block.end, 0, block.start, block.end))
        if block.kind in ('text', 'atx', 'boundary'):
            if block.continuation:
                if block.prefix:
                    blank(output, block.start, block.start + block.prefix)
                paragraphs[-1] = (paragraphs[-1][0], block.end)
            else:
                paragraphs.append((block.start, block.end))
        elif block.table:
            if tables is not None:
                tables[block.start] = block.table
            blank(output, block.start, block.start + block.prefix)
            for a, b in block.table.cells:
                cell_starts.add(block.start + a)
                paragraphs.append((block.start + a, block.start + b))
            if block.table.overflow is not None:
                # GFM discards cells beyond the header width.
                blank(output, block.start + block.table.overflow, block.end)
        else:
            blank(output, block.start, block.end)
            if block.kind in ('html', 'raw', 'comment'):
                # The whole line is unavailable to Markdown, but HTML after
                # a closing tag or comment still reaches the renderer.
                markup_spans.append((block.start, block.end))
            elif block.definition:
                # Definitions apply to the whole document, including when a
                # hidden parent surrounds the definition but not its use.
                key, ds, de = block.definition
                definitions.setdefault(key, (ds, de, decode(text[ds:de])))
    if references:
        definitions.update({key: (-1, -1, target) for key, target in references.items()})
    source = ''.join(output)
    scope_ends, markers = {}, []
    for start, end in paragraphs:
        mask_inline(output, source, start, end, inline_names, definitions,
                    in_cell=start in cell_starts, tight=layout.tight(start), code_spans=code_spans, autolinks=autolinks,
                    markup_spans=markup_spans, scope_ends=scope_ends)
    if markup_spans:
        # Only raw HTML survives rendering verbatim. A literal "-->" in
        # ordinary prose or code becomes "--&gt;" and cannot close a comment.
        markup = [MARKUP] * len(text)
        for start, end in markup_spans:
            markup[start:end] = text[start:end]
        # A quote prefix on a continuation line is not a tag terminator.
        # Pad it with whitespace so attributes retain their original offsets.
        for start, end in prefixes:
            blank(markup, start, end)
        mask_html(output, ''.join(markup), scope_ends, containers, markers)
    # Images and hidden ancestors may erase a whole literal. Only restore
    # visible literals in structural labels, never in explanatory prose.
    for spans, delimiter in ((code_spans, '`'), (autolinks, '<')):
        if spans:
            for opening in list(spans):
                if output[opening] != delimiter:
                    del spans[opening]
                    continue
                output[opening] = MARKUP
    document = Document(source, ''.join(output), paragraphs, cell_starts, definitions, markers)
    if keep_comments:
        return Document(source, document.with_markers(document.inline), paragraphs, cell_starts, definitions, markers)
    return document


def active_mask(text, keep_comments=False, inline_names=(), *, list_items=None, dividers=None):
    return parse_document(text, keep_comments, inline_names, list_items=list_items, dividers=dividers).visible


def mask_inline(output, masked, i, limit, inline_names, definitions, *,
                in_cell, tight, code_spans, autolinks, markup_spans, scope_ends):
    """Collect only markup that can affect the surrounding HTML."""
    brackets = []
    while i < limit:
        # Wait until the closing bracket to consume a destination. This lets
        # code spans win over link examples, and nested images parse first.
        if masked[i] in '[]' and not escaped(masked, i):
            if masked[i] == '[':
                brackets.append((i, len(markup_spans)))
            elif brackets:
                opening, first_span = brackets.pop()
                image = is_image(masked, opening)
                stop = None
                if masked.startswith('(', i + 1, limit):
                    parsed = inline_destination(masked, i + 1, limit)
                    if parsed:
                        stop = parsed[2]
                if stop is None and definitions:
                    # Only the first bracket pair contains inline markup. A
                    # resolved reference ID cannot open a tag or code span.
                    _, stop = reference_target(masked, opening, i, limit, definitions, in_cell=in_cell)
                if stop is not None:
                    if image:
                        # Alt text is rendered as an attribute. No tag in it
                        # can open or close a hidden ancestor outside the image.
                        del markup_spans[first_span:]
                        hide_inline(output, opening + 1, i)
                    i = stop
                    continue
            i += 1
            continue
        if masked[i] == '<' and not escaped(masked, i):
            # Angle-bracket URLs render as one external link. Brackets and
            # backticks inside it cannot start an independent Markdown span.
            autolink = AUTOLINK.match(masked, i, limit)
            if autolink:
                hide_inline(output, i, autolink.end())
                if autolinks is not None:
                    autolinks[i] = autolink.end()
                    output[i] = '<'
                i = autolink.end()
                continue
            special = SPECIAL_HTML.match(masked, i, limit)
            if special:
                token = special_html_end(special)
                close = masked.find(token, special.end(), limit)
                if close >= 0:
                    markup_spans.append((i, close + len(token)))
                    hide_inline(output, i, close + len(token))
                    i = close + len(token)
                    continue
            tag = HTML_TAG.match(masked, i, limit)
            if tag:
                # Attribute contents cannot start code spans or comments.
                markup_spans.append(tag.span())
                name = tag['name'].casefold()
                # Direct text of a tight list item has no surrounding <p>.
                # Let the <li> close ordinary inline tags across child blocks.
                if in_cell or name == 'p' or (not tight and name not in FORMATTING_TAGS
                                              and name not in ('pre', 'button') and not BLOCK_TAG.match(f'<{name}>')):
                    scope_ends[i] = limit
                # An apparent raw-text opener may be image alt text. Scan
                # through the closing bracket before interpreting its scope.
                i = tag.end()
                continue
        if masked.startswith('<!--', i) and not escaped(masked, i):
            close = masked.find('-->', i + 4, limit)
            if close >= 0:
                markup_spans.append((i, close + 3))
                hide_inline(output, i, close + 3)
                i = close + 3
                continue
        if masked[i] != '`' or escaped(masked, i): i += 1; continue
        end = i + 1
        while end < limit and masked[end] == '`': end += 1
        run, search = masked[i:end], end
        while True:
            closing = masked.find(run, search, limit)
            if closing < 0: break
            stop = closing + len(run)
            if masked[closing - 1] != '`' and (stop == limit or masked[stop] != '`'):
                hide_inline(output, i, stop)
                if code_spans is not None:
                    code_spans[i] = (end, closing)
                    output[i] = masked[i]
                # A formatted capability name is a label; other code remains an example.
                if inline_names and masked[end:closing].strip().casefold() in inline_names:
                    output[end:closing] = masked[end:closing]
                i = stop; break
            search = stop
        if closing < 0: i = end


def is_image(text, opening):
    return opening > 0 and text[opening - 1] == '!' and not escaped(text, opening - 1)


def decode(value):
    return html.unescape(re.sub(r'\\([!"#$%&\'()*+,\-./:;<=>?@\[\]\\^_`{|}~])', r'\1', value))


def label_key(value, *, in_cell=False):
    # Reference IDs are normalized as source text, unlike displayed labels.
    # GFM removes the pipe escape before parsing a cell's inline content.
    # Normalize only the lookup key, keeping all original destination offsets.
    if in_cell:
        value = value.replace(r'\|', '|')
    return ' '.join(value.split()).casefold()


def reference_target(source, opening, close, limit, definitions, *, in_cell=False):
    """Resolve full, collapsed and shortcut references for both images and links."""
    end = close + 1
    key = label_key(source[opening + 1:close], in_cell=in_cell)
    if end < limit and source[end] == '[':
        ref_end = label_end(source, end, limit, reference=True)
        # Only literal [] collapses. A whitespace-only ID is invalid even
        # when the first label has a definition. An unclosed suffix leaves
        # the first label eligible as a shortcut reference.
        if ref_end is not None:
            if ref_end != end + 1:
                key = label_key(source[end + 1:ref_end], in_cell=in_cell)
                if not key:
                    return None, None
            end = ref_end + 1
    return (definitions[key], end) if key in definitions else (None, None)


def label_end(text, start, limit, *, reference=False):
    depth, i = 1, start + 1
    while i < min(limit, start + 1001):
        if text[i] == '\\': i += 2; continue
        if text[i] == '[':
            if reference: return None
            depth += 1
        if text[i] == ']':
            depth -= 1
            if depth == 0: return i
            # A nested image's title or destination can contain a literal
            # bracket that does not participate in the outer label.
            if text.startswith('(', i + 1, limit):
                parsed = inline_destination(text, i + 1, limit)
                if parsed:
                    i = parsed[2]
                    continue
        if text.startswith('\n\n', i): return None
        i += 1
    return None


def destination(text, i, limit):
    if i < limit and text[i] == '<':
        start = i + 1; i += 1
        while i < limit:
            if text[i] == '\\': i += 2; continue
            if text[i] in '\r\n<': return None
            if text[i] == '>': return start, i, i + 1
            i += 1
        return None
    start, depth = i, 0
    while i < limit:
        char = text[i]
        if char == '\\': i += 2; continue
        if char.isspace() or (char == ')' and not depth): break
        if char == '<': return None
        if char == '(': depth += 1
        if char == ')': depth -= 1
        i += 1
    if depth or i > limit: return None
    return start, i, i


def whitespace(text, i, limit):
    while i < limit and text[i].isspace(): i += 1
    return i


INCOMPLETE_TITLE = object()


def title_close(text, i, limit, close):
    """Return the end offset, None for invalid syntax, or INCOMPLETE_TITLE."""
    while i < limit:
        if text[i] == '\\': i += 2; continue
        if close == ')' and text[i] == '(': return None
        if text[i] == '\n' and BLANK_LINE.match(text, i): return None
        if text[i] == close: return i + 1
        i += 1
    return INCOMPLETE_TITLE


def inline_destination(text, opening, limit):
    """Return the destination and closing offset for a complete inline link."""
    parsed = destination(text, whitespace(text, opening + 1, limit), limit)
    if parsed is None:
        return None
    ds, de, stop = parsed
    after = whitespace(text, stop, limit)
    if after > stop and after < limit and text[after] in ('"', "'", '('):
        close = ')' if text[after] == '(' else text[after]
        title = title_close(text, after + 1, limit, close)
        if title is None or title is INCOMPLETE_TITLE:
            return None
        after = whitespace(text, title, limit)
    if after < limit and text[after] == ')' and not BLANK_LINE.search(text, opening, after):
        return ds, de, after + 1
    return None


def definition_continuations(lines, index, containers):
    """A definition can use lazy paragraph continuations until a block break."""
    for n in range(index + 1, len(lines)):
        raw = lines[n]
        depth, content = strip_containers(raw.rstrip('\r\n').expandtabs(4), containers)
        if block_boundary(content) or table_start(lines, n, content, containers):
            return
        # Only quote marks need removing. Preserve tabs and indentation in
        # the original line, even if a tab straddles the list's content column.
        prefix = quote_prefix_end(raw, sum(indent is None for indent, _ in containers[:depth]))
        yield ' ' * prefix + raw[prefix:]


def definition_end(source, end, continuation):
    """An invalid next-line title leaves the destination itself valid."""
    length, tail = len(source), source[end:]
    fallback = None
    if not tail.strip():
        fallback = length
        tail = next(continuation, '')
        length += len(tail)
    elif not tail[0].isspace():
        return None
    tail = tail.lstrip()
    if not tail or tail[0] not in ('"', "'", '('):
        return fallback
    close = ')' if tail[0] == '(' else tail[0]
    tail = tail[1:]
    while True:
        stop = title_close(tail, 0, len(tail), close)
        if stop is None:
            return fallback
        if stop is not INCOMPLETE_TITLE:
            return length if not tail[stop:].strip() else fallback
        tail = next(continuation, '')
        if not tail:
            return fallback
        length += len(tail)


def reference_block(lines, index, base, containers, items):
    source = lines[index]
    start = source.index('[')
    continuation = definition_continuations(lines, index, containers)
    close = label_end(source, start, len(source), reference=True)
    while close is None and len(source) - start < 1001:
        more = next(continuation, '')
        if not more:
            return None
        source += more
        close = label_end(source, start, len(source), reference=True)
    if close is None or source[close + 1:close + 2] != ':':
        return None
    key = label_key(source[start + 1:close])
    if not source[close + 2:].strip():
        source += next(continuation, '')
    i = whitespace(source, close + 2, len(source))
    parsed = destination(source, i, len(source))
    if not key or parsed is None or parsed[2] == i:
        return None
    ds, de, end = parsed
    stop = definition_end(source, end, continuation)
    if stop is None:
        return None
    return Block(base, base + stop, 'definition', items, (key, base + ds, base + de))


def block_lines(text):
    """Yield original lines with the same code decisions as link analysis."""
    for block in document_blocks(text):
        for line in text[block.start:block.end].splitlines(keepends=True):
            yield line, block.kind in ('code', 'raw')


def definition_data(text, *, inline_names=(), references=None):
    document = parse_document(text, inline_names=inline_names, references=references)
    return document.definitions, document.visible


def references(text):
    return {key: value[2] for key, value in definition_data(text)[0].items()}


def analyze(text, references=None, *, headings=None, tables=None, code_spans=None, labels=None):
    autolinks = {} if labels is not None else None
    document = parse_document(text, headings=headings, references=references, tables=tables,
                              code_spans=code_spans, autolinks=autolinks)
    return document_links(text, document, labels, autolinks), document.visible


def document_links(text, document, labels=None, autolinks=None):
    """Extract links from an existing block and visibility analysis."""
    definitions, visible, source = document.definitions, document.visible, document.source
    found = []

    def scan(begin, limit, in_cell):
        i = begin
        while i < limit:
            if visible[i] == '\\': i += 2; continue
            if visible[i] != '[': i += 1; continue
            close = label_end(visible, i, limit)
            if close is None: i += 1; continue
            image = is_image(visible, i)
            end, target_span = close + 1, None
            if end < limit and visible[end] == '(':
                parsed = inline_destination(source, end, limit)
                if parsed is not None:
                    ds, de, end = parsed
                    target_span = ds, de, decode(text[ds:de])
            if target_span is None:
                target_span, end = reference_target(source, i, close, limit, definitions, in_cell=in_cell)
            if target_span is None: i += 1; continue
            ds, de, target = target_span
            position = len(found)
            if not image and '[' in visible[i + 1:close]:
                # An ordinary link closes any enclosing link label. Images
                # can be linked, but their alt text cannot contain live links.
                scan(i + 1, close, in_cell)
                if any(not child.image for child in found[position:]):
                    i = close + 1
                    continue
            found.insert(position, Link(decode(source[i + 1:close]), target, i - int(image), end, ds, de, image))
            i = end
    for begin, limit in document.paragraphs:
        scan(begin, limit, begin in document.cell_starts)
    if labels is not None:
        labels.extend(prose_mask(found, document.inline, keep_labels=True, fill=MARKUP))
        for opening, end in (autolinks or {}).items():
            labels[opening + 1:end - 1] = text[opening + 1:end - 1]
    return found


def links(text):
    return analyze(text)[0]


def document_destinations(document, links):
    """Index each relocatable position once, independently of reference counts.

    An effective definition inside a reviewed block belongs to that block,
    even if its last use elsewhere disappears. Outside reviewed blocks retain
    the usual behavior of leaving unused definitions untouched.
    """
    result = {link.destination_start: (link.destination_end, link.target) for link in links}
    if not document.definitions or not document.markers:
        return result
    markers = iter(document.markers)
    next_marker = next(markers, None)
    inside = False
    # Definitions are in document order. The parser keeps the first definition
    # for each normalized reference ID, excluding shadowed definitions.
    for start, end, target in document.definitions.values():
        while next_marker and next_marker[0] < start:
            parts = marker_parts(next_marker[1])
            if parts and parts[0] in ('content', 'claim', 'endcontent', 'endclaim'):
                inside = parts[0] in ('content', 'claim')
            next_marker = next(markers, None)
        if inside:
            result[start] = (end, target)
    return result


def prose_mask(links, visible, *, keep_labels=False, fill=' '):
    """Preserve source offsets while hiding destinations and images."""
    prose = list(visible)
    for link in links:
        if keep_labels and not link.image:
            close = label_end(visible, link.start, link.end)
            blank(prose, close, link.end, fill)
            blank(prose, link.start, link.start + 1, fill)
        else:
            blank(prose, link.start, link.end, fill)
    return ''.join(prose)


def body_mask(links, visible, spans):
    """Preserve source offsets for slicing claims, sections and individual cells."""
    prose = prose_mask(links, visible)
    output = ['\n' if ch == '\n' else ' ' for ch in visible]
    for start, end in spans:
        output[start:end] = prose[start:end]
    return ''.join(output)


class HiddenFormatting:
    """HTML reconstructs active formatting after paragraphs, list items and quotes.

    A table cell or caption establishes a new formatting context. Its closing
    tags cannot pop formatting outside the cell, even in a nested table.
    """

    def __init__(self, prose):
        self.prose = prose
        self.tables = []
        self.cells = [{}]
        self.markdown_cell = None

    def close_cell(self, end):
        for start, _ in self.cells.pop().values():
            hide_inline(self.prose, start, end)

    def boundary(self, name, closing, pos):
        if self.markdown_cell is not None and pos >= self.markdown_cell:
            self.close_cell(self.markdown_cell)
            self.markdown_cell = None
        if name == 'table' and not closing:
            self.tables.append(len(self.cells))
        elif self.tables and (name in TABLE_LEVEL or name in ('td', 'th')):
            if len(self.cells) > self.tables[-1]:
                self.close_cell(pos)
            if name == 'table':
                self.tables.pop()
            elif not closing and name in ('td', 'th', 'caption'):
                self.cells.append({})

    def tag(self, tag, name, inline_end, hidden):
        if inline_end is not None and self.markdown_cell is None:
            self.markdown_cell = inline_end
            self.cells.append({})
        # HTML can reconstruct an inner formatting element after a crossing
        # end tag. Closing </strong> must not also end a hidden <em>.
        active = self.cells[-1]
        if name in active:
            start, depth = active[name]
            depth += -1 if tag['closing'] else 1
            if depth:
                active[name] = start, depth
            else:
                hide_inline(self.prose, start, tag.end())
                del active[name]
                return start
        elif hidden:
            active[name] = tag.start(), 1
        return None

    def finish(self):
        if self.markdown_cell is not None:
            self.close_cell(self.markdown_cell)
        while self.cells:
            self.close_cell(len(self.prose))


@dataclass(frozen=True)
class ElementScope:
    name: str
    start: int
    container: tuple[int, int]
    inline_end: int | None
    button_scope: bool = False

    @property
    def end(self):
        return self.inline_end or self.container[1]


@dataclass
class TableScope:
    # A table, group or row hides cells, but not paragraphs that the HTML
    # parser moves outside the table. Each nested table has its own boundary.
    depth: int = 0
    hidden_level: int | None = None
    end: int = 0
    cell: bool = False


class HiddenElements:
    """Track an ordinary hidden ancestor and its nested elements in source order."""

    def __init__(self, prose):
        self.prose = prose
        self.stack = []
        self.tables = [TableScope()]

    def close(self, depth, pos):
        # The whole subtree is hidden. Mask it once, when its root closes.
        if depth == 0 and self.stack:
            hide_inline(self.prose, self.stack[0].start, pos)
        del self.stack[depth:]

    def expire(self, pos):
        while self.stack and self.stack[-1].end <= pos:
            self.close(len(self.stack) - 1, self.stack[-1].end)

    def close_inline(self, pos, after=None):
        while self.stack:
            top = self.stack[-1]
            if after is None:
                if top.inline_end is None:
                    break
            elif top.start <= after or top.name not in ('span', 'ins'):
                break
            self.close(len(self.stack) - 1, pos)

    def table_boundary(self, tag, element, hidden):
        name = element.name
        if name == 'table' and not tag['closing']:
            self.tables.append(TableScope(len(self.stack)))
        table = self.tables[-1]
        if table.cell:
            # A sibling cell or row implicitly closes all cell descendants.
            self.close(table.depth, element.start)
            table.cell = False
        if name == 'table' and tag['closing']:
            if len(self.tables) > 1:
                self.tables.pop()
            return False
        level = TABLE_LEVEL.get(name)
        if table.hidden_level is not None and (element.start >= table.end or
                                               (level is not None and level <= table.hidden_level)):
            table.hidden_level = None
        if tag['closing']:
            return False
        if name in CELL_TAGS:
            table.cell = True
            table.depth = len(self.stack)
            return hidden or table.hidden_level is not None
        if hidden and table.hidden_level is None:
            table.hidden_level, table.end = level, element.end
        return False

    def tag(self, tag, name, scope, inline_end, hidden):
        # A paragraph end outside a button cannot close an ancestor inside
        # the button's HTML scope. Keep that ancestor until its own end tag.
        if name == 'button' and not tag['closing']:
            for i in range(len(self.stack) - 1, -1, -1):
                opened = self.stack[i]
                if opened.inline_end is None or opened.container != scope:
                    break
                self.stack[i] = replace(opened, inline_end=None, button_scope=True)
        # These opening tags end a rendered paragraph even when they occur
        # mid-line. A stray closing block tag must not pop a hidden span.
        if not tag['closing'] and name in ('hr', 'p', 'pre'):
            self.close_inline(tag.start())
        if name in VOID_TAGS or (name == 'p' and inline_end is None):
            return
        element = ElementScope(name, tag.start(), scope, inline_end)
        block = inline_end is None and BLOCK_TAG.match(f'<{name}>')
        if block and not tag['closing']:
            # Starting a block can implicitly close its enclosing paragraph.
            # Process the new tag even if that paragraph was already hidden.
            self.close_inline(tag.start())
        if name in TABLE_LEVEL or name in CELL_TAGS:
            hidden = self.table_boundary(tag, element, hidden)
            if name not in CELL_TAGS or tag['closing']:
                return
        if not tag['closing']:
            # Include visible children so their end tags do not pop an
            # identically named hidden ancestor. Non-void "/>" stays open.
            if hidden or self.stack:
                self.stack.append(element)
            return
        # A block end tag in a child quote/list may close an ancestor.
        # Inline tags, on the other hand, cannot escape their own cell or
        # paragraph. Nested tables always form a separate scope.
        for i in range(len(self.stack) - 1, self.tables[-1].depth - 1, -1):
            opened = self.stack[i]
            if opened.name == name and (block or (opened.container == scope and
                                                   (opened.button_scope or opened.inline_end == inline_end))):
                self.close(i, tag.end())
                break


def mask_html(prose, source, scope_ends, containers, markers):
    """Scan the aligned HTML stream, resuming exactly after each literal."""
    limit = len(prose)
    hidden = HiddenElements(prose)
    formatting = HiddenFormatting(prose)
    # Multiple containers can start on the same line (e.g. "> - ...").
    # Visit the outer one first, keeping its end when the inner one exits.
    containers.sort(key=lambda span: (-span[0], span[1]))
    active = []
    cursor = 0
    while tag := HTML_TOKEN.search(source, cursor):
        cursor = tag.end()
        # Ordinary inline elements close with their paragraph or cell.
        # Raw text consumes even the renderer's delimiters until its end tag.
        hidden.expire(tag.start())
        end = html_literal_end(source, tag, limit)
        if end is not None:
            hide_inline(prose, tag.start(), end)
            if (tag[0] == '<!--' and MANAGEMENT_COMMENT.match(source, tag.start(), end)
                    and source.endswith('-->', tag.start(), end)):
                # Even hidden claims need boundaries. Their invisible bodies
                # cannot supply evidence or explanations.
                markers.append((tag.start(), source[tag.start():end]))
            cursor = end
            continue
        name = tag['name'].casefold()
        while containers and containers[-1][0] <= tag.start():
            active.append(containers.pop())
        while active and active[-1][1] <= tag.start():
            active.pop()
        # Keep the identity of the scope as well as its end. In particular,
        # the last paragraph and the enclosing document can end together.
        inline_end = scope_ends.get(tag.start())
        scope = active[-1] if active else (0, limit)
        if name == 'pre' and not tag['closing']:
            # mask_inline only assigns an inline end to <pre> in a table
            # cell. The cell has no implicit paragraph to close, and its
            # closing tag ends even an unterminated example.
            if inline_end is None:
                hidden.close_inline(tag.start())
            boundary = inline_end or scope[1]
            cursor = preformatted_end(source, cursor, boundary) or boundary
            hide_inline(prose, tag.start(), cursor)
            continue
        is_hidden = not tag['closing'] and (name == 'template' or any(
            re.match(r'\s+hidden(?=[\s=]|$)', attr[0], re.I) for attr in HTML_ATTRIBUTE.finditer(tag['attrs'])))
        formatting.boundary(name, tag['closing'], tag.start())
        if name in FORMATTING_TAGS:
            # Track these even inside a hidden ordinary element. Reconstructed
            # formatting can outlive that element's Markdown container.
            closed = formatting.tag(tag, name, inline_end, is_hidden)
            if closed is not None:
                # Ordinary inline descendants are popped, not reconstructed.
                hidden.close_inline(tag.end(), after=closed)
        else:
            hidden.tag(tag, name, scope, inline_end, is_hidden)
        hide_inline(prose, *tag.span())
    hidden.expire(limit)
    formatting.finish()


def visible_text(mask):
    """Decode only after slicing an aligned mask. Format controls carry no prose."""
    return re.sub(r'[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]', '', html.unescape(mask))


def mask_urls(prose):
    """Keep adjacent Chinese punctuation and any following explanation."""
    return BARE_URL.sub(lambda match: ' ' * len(match[0]), prose)


def status_mask(text):
    """Keep visible status labels, excluding bare URLs and paths such as unknown.py."""
    return visible_status(*analyze(text))


def visible_status(links, visible):
    prose = mask_urls(prose_mask(links, visible, keep_labels=True))
    output = list(prose)
    for match in re.finditer(r'(?<![\w./-])[\w./-]+\.[a-zA-Z]\w*\b', prose):
        blank(output, *match.span())
    # Underscore emphasis would otherwise prevent a word boundary. Preserve
    # underscores inside identifiers and paths, and the offsets of claim markers.
    for match in re.finditer(r'(?<![\w\\])(_{1,3})(?![\s_])[^\n]*?(?<![\s_])\1(?!\w)', prose):
        blank(output, *match.span(1))
        blank(output, match.end() - len(match[1]), match.end())
    return ''.join(output)


def destination_path_end(raw, target):
    """Locate the decoded URL's path boundary in the original Markdown."""
    path = target.partition('?')[0].partition('#')[0]
    if path == target:
        return len(raw)
    if raw == target:
        return len(path)
    # Escapes and character references can shorten the path or encode the
    # separator itself. Never split at the '#' of a numeric entity in a path.
    for pos in range(len(path), len(raw)):
        if raw[pos] in '\\&#?' and decode(raw[:pos]) == path:
            return pos
    raise ValueError(f'cannot locate Markdown URL path boundary: {raw}')


def rewrite(text, transform, *, path_only=False):
    """Pass decoded targets to transform, optionally replacing just their paths."""
    document = parse_document(text)
    destinations = document_destinations(document, document_links(text, document))
    edits = {}
    for start, (end, target) in destinations.items():
        replacement = transform(target)
        if replacement is None:
            continue
        if path_only:
            end = start + destination_path_end(text[start:end], target)
            target = text[start:end]
        if replacement != target:
            edits[start, end] = replacement
    for (start, end), value in sorted(edits.items(), reverse=True): text = text[:start] + value + text[end:]
    return text

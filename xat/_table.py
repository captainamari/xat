"""终端结果表：中文显示宽度、完整换行和窄窗口回退，不引入渲染依赖。"""
import os
import unicodedata


def clean(value):
    # 保留换行；控制字符以可见文本呈现，避免内容移动光标、破坏表格。
    return ''.join(char if char == '\n' or not unicodedata.category(char).startswith('C')
                   else repr(char)[1:-1] for char in str(value))


def cell_width(text):
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1 for c in text)


def wrap(text, width):
    lines = []
    for paragraph in clean(text).split('\n'):
        line, used = '', 0
        for char in paragraph:
            size = cell_width(char)
            if used + size > width and line:
                lines.append(line)
                line, used = '', 0
            line += char
            used += size
        lines.append(line)
    return lines


def terminal_width(stream):
    try:
        return max(1, os.get_terminal_size(stream.fileno()).columns)
    except (AttributeError, OSError, ValueError):
        return 120


def table(headers, rows, stream, *, width=None):
    """第 2 列为完整方法名＋路径；剩余列按内容宽度布局。"""
    if not rows:
        return
    width = terminal_width(stream) if width is None else width
    rows = [[clean(v) for v in row] for row in rows]
    widths = [max(cell_width(headers[i]), max(cell_width(line) for row in rows
                  for line in row[i].split('\n'))) for i in range(len(headers))]
    available = width - (3 * len(headers) + 1) - sum(widths[i] for i in range(len(headers)) if i != 1)
    if available < 26:
        # 窄屏逐条输出，字段和值完整保留。
        for row in rows:
            for heading, value in zip(headers, row):
                for line in wrap(f'{heading}：{value}', max(2, width)):
                    print(line, file=stream)
            print(file=stream)
        return
    widths[1] = min(widths[1], available)

    def border(left, joint, right):
        print(left + joint.join('─' * (n + 2) for n in widths) + right, file=stream)

    def render(row):
        cells = [wrap(value, n) for value, n in zip(row, widths)]
        for line_index in range(max(map(len, cells))):
            parts = []
            for lines, n in zip(cells, widths):
                text = lines[line_index] if line_index < len(lines) else ''
                parts.append(' ' + text + ' ' * (n - cell_width(text) + 1))
            print('│' + '│'.join(parts) + '│', file=stream)

    border('┌', '┬', '┐')
    render(headers)
    border('├', '┼', '┤')
    for index, row in enumerate(rows):
        render(row)
        if index + 1 < len(rows): border('├', '┼', '┤')
    border('└', '┴', '┘')

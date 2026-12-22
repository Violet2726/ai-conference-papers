"""Sixty synthetic research layouts. A family belongs to exactly one evaluation split."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas


@dataclass(frozen=True, slots=True)
class Layout:
    name: str
    topic: tuple[str, str]
    width: int
    height: int
    margin: int
    columns: int
    features: tuple[str, ...] = ()


LAYOUTS = (
    Layout("article", ("prediction error", "预测误差"), 612, 792, 66, 1),
    Layout("proceedings", ("sparse retrieval", "稀疏检索"), 595, 842, 43, 2),
    Layout("review", ("confidence intervals", "置信区间"), 612, 792, 89, 1, ("lines",)),
    Layout("brief", ("language coverage", "语言覆盖范围"), 460, 648, 36, 1, ("rule",)),
    Layout("abstract", ("calibration drift", "校准漂移"), 595, 842, 53, 2, ("lead",)),
    Layout("experiment", ("sampling bias", "抽样偏差"), 612, 792, 50, 1, ("table",)),
    Layout("analysis", ("data selection", "数据选择"), 612, 792, 42, 2, ("chart",)),
    Layout("letter", ("ranking stability", "排名稳定性"), 532, 744, 48, 1, ("note",)),
    Layout("apparatus", ("error rates", "错误率"), 595, 842, 53, 2, ("math",)),
    Layout("working-paper", ("model selection", "模型选择"), 612, 792, 75, 1, ("links", "rule")),
    Layout("methods", ("training costs", "训练成本"), 612, 792, 44, 2, ("table", "note")),
    Layout("case-study", ("missing observations", "观测缺失"), 640, 874, 58, 1, ("chart", "links")),
    Layout("wide-report", ("similarity scores", "相似度分数"), 792, 612, 49, 2, ("math", "rule")),
    Layout("poster", ("regional variation", "区域差异"), 936, 720, 46, 3, ("table", "chart")),
    Layout(
        "monograph",
        ("measurement uncertainty", "测量不确定性"),
        508,
        796,
        70,
        1,
        ("rule", "note", "links"),
    ),
)
DEVELOPMENT_COUNT = 48
TOTAL = len(LAYOUTS) * 4
CONTEXTS = (
    ("small batches", "小批次"),
    ("noisy settings", "噪声环境"),
    ("long sequences", "长序列"),
    ("new domains", "新领域"),
)
HEADINGS = (
    ("Study design", "研究设计"),
    ("Data collection", "数据采集"),
    ("Measured outcomes", "观测结果"),
    ("Alternative explanations", "其他解释"),
    ("Limits of the study", "研究局限"),
)
# The probe phrases are independent acceptance anchors in the rendered text layer.
PASSAGES = (
    (
        "We compare the two methods across {n} independent trials. "
        "Each trial follows the same sampling rule.",
        "我们在 {n} 次独立试验中比较两种方法。每次试验都遵循相同的抽样规则。",
        "独立试验",
    ),
    (
        "The control group contains {n} examples. "
        "We keep the evaluation data separate from the training set.",
        "对照组包含 {n} 个样本。我们将评估数据与训练集分开。",
        "对照组",
    ),
    (
        "The second estimate uses {n} observations from a separate source. "
        "The difference does not establish causality.",
        "第二个估计值使用另一来源的 {n} 条观测记录。该差异不能证明因果关系。",
        "不能证明因果关系",
    ),
    (
        "We repeat the analysis with {n} additional samples. "
        "The observed gain might depend on the initial conditions.",
        "我们使用另外 {n} 个样本重复分析。观测到的增益可能取决于初始条件。",
        "初始条件",
    ),
    (
        "The final comparison covers {n} experimental units. "
        "We report the uncertainty of the measured effect.",
        "最终比较涵盖 {n} 个实验单元。我们报告所测效应的不确定性。",
        "实验单元",
    ),
    (
        "The validation set has {n} records. We apply the same stopping rule across all groups.",
        "验证集有 {n} 条记录。我们对所有组使用相同的停止规则。",
        "停止规则",
    ),
)


@dataclass(slots=True)
class Specimen:
    number: int
    family: str
    data: bytes
    translations: dict[str, str]
    anchors: list[list[tuple[str, str]]]


def _text(canvas, x, y, text, width, size=11.0, font="Times-Roman"):
    lines = simpleSplit(text, font, size, width)
    block = canvas.beginText(x, y)
    block.setFont(font, size, leading=size * 1.25)
    for line in lines:
        block.textLine(line)
    canvas.drawText(block)
    return y - len(lines) * size * 1.25


def _illustrate(c: Canvas, layout: Layout, number: int, page: int):
    x = layout.margin
    w = layout.width - 2 * x
    y = 110
    if "table" in layout.features:
        for r in range(5):
            c.line(x, y - 4 + 16 * r, x + w * 0.48, y - 4 + 16 * r)
            if r < 4:
                for col in range(3):
                    c.setFont("Times-Roman", 10)
                    c.drawRightString(
                        x + w * (col + 1) * 0.14, y + 16 * r, str(number + 10 * page + r * 3 + col)
                    )
    if "chart" in layout.features:
        x0 = x + w * 0.55
        c.line(x0, y, x0 + w * 0.4, y)
        for i in range(6):
            c.setFillColorRGB(0.22, 0.32 + i * 0.042, 0.52)
            c.rect(
                x0 + w * (0.014 + 0.063 * i),
                y,
                w * 0.046,
                14 + ((page * 3 + i * 9 + number) % 42),
                fill=1,
                stroke=0,
            )
        c.setFillColorRGB(0, 0, 0)
    if "math" in layout.features:
        c.setFont("Times-Italic", 14)
        c.drawCentredString(layout.width / 2, y + 28, "f(x) = a x + b")
        c.drawRightString(layout.width - x, y + 28, f"({page})")
    if "lines" in layout.features:
        c.setFillGray(0.54)
        c.setFont("Helvetica", 8)
        for n in range(14):
            c.drawRightString(x - 22, layout.height - 146 - 25 * n, str((page - 1) * 14 + n + 1))
        c.setFillGray(0)
    if "note" in layout.features or "links" in layout.features:
        c.line(x, 82, x + 88, 82)
        c.setFont("Times-Roman", 9)
        url = f"https://example.org/studies/{number}/{page}"
        c.drawString(x, 64, url)
        c.linkURL(url, (x, 61, x + 160, 74), relative=0, thickness=0)
    c.setFont("Times-Roman", 10)
    c.drawCentredString(layout.width / 2, 32, str(page))


def make_specimen(number: int) -> Specimen:
    if not 1 <= number <= TOTAL:
        raise ValueError("Study number out of range")
    family, variant = divmod(number - 1, 4)
    layout = LAYOUTS[family]
    context = CONTEXTS[variant]
    title = f"Measuring {layout.topic[0]} in {context[0]}"
    zh = f"衡量{context[1]}中的{layout.topic[1]}"
    pairs = {title: zh, **dict(HEADINGS)}
    anchors = []
    data = BytesIO()
    paper = Canvas(data, pagesize=(layout.width, layout.height), invariant=1, pageCompression=1)
    paper.setTitle(title)
    paper.setAuthor("Synthetic structural evaluation")
    margin = layout.margin
    gutter = 21
    usable = layout.width - 2 * margin
    width = (usable - (layout.columns - 1) * gutter) / layout.columns
    for i, (heading, _zh) in enumerate(HEADINGS):
        page = i + 1
        paper.bookmarkPage(f"s{page}")
        paper.addOutlineEntry(heading, f"s{page}")
        y = layout.height - 60
        if "rule" in layout.features:
            paper.line(margin, y + 21, layout.width - margin, y + 21)
        if i == 0:
            y = _text(paper, margin, y, title, usable, 15, "Times-Bold") - 21
        y = _text(paper, margin, y, heading, usable, 13, "Times-Bold") - 22
        columns = [y] * layout.columns
        probes = []
        for row in range(6):
            num = 1000 + number * 50 + i * 7 + row
            source, translation, anchor = PASSAGES[(row + i + variant) % 6]
            source, translation = source.format(n=num), translation.format(n=num)
            pairs[source] = translation
            probes.append((str(num), anchor))
            col = row * layout.columns // 6
            tx = margin + col * (width + gutter)
            font = "Times-Roman" if variant != 3 else "Helvetica"
            size = (10 if layout.columns > 1 or layout.width < 510 else 11) - (
                0.4 if variant == 3 else 0
            )
            if "lead" in layout.features and row == 0:
                y = _text(paper, margin, y, source, usable, size, font) - 20
                columns = [y] * layout.columns
            else:
                columns[col] = _text(paper, tx, columns[col], source, width, size, font) - 18
        if min(columns) < 176:
            raise ValueError(f"Overlapping test material in {layout.name}")
        _illustrate(paper, layout, number, page)
        anchors.append(probes)
        paper.showPage()
    paper.save()
    return Specimen(number, layout.name, data.getvalue(), pairs, anchors)

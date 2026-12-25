#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验团队技能是否符合“技能名 + 是什么/为什么/怎么做”固定结构、P→D→C→A 流程、验收条件与转向条件要求。

结构约定：
- 一个 H1 文档标题（技能名）；
- H2 主章节依次为 是什么、为什么、怎么做；
- 怎么做 下的 H3 子节依次为 流程、约束、规则。

除了结构检查，还会检查：
- 文档标题是否与 name 一致；必需 H2/H3 是否恰好各出现一次；
- frontmatter 的 name/description 是否齐全；version 若存在是否为语义化版本；
  平台专属字段只在 --check-own-frontmatter 时额外检查；
- description 是否在排除边界之前写了触发短语与产出，是否含至少 3 个
  引号触发短语、至少 2 个排除场景，以及是否超过 1024 字符；
- 关键任务至少 1 个；为什么、约束、规则不设条数下限，只检查内容有效性；
- 流程是否包含整体终态条件、P 计划 / D 执行 / C 检查 / A 改进四个阶段；
- 关键任务表头是否为 关键任务、依赖、前馈（Guides）、行动（Action）、
  验收条件（Sensors）、转向条件（Steering）六列，缺列或合并列报错；
- 每个关键任务是否标注（自由度：低/中/高），依赖是否为“无”或有效任务编号、
  无自依赖与循环依赖；低自由度四环节必填，中自由度前馈/验收/转向必填，
  高自由度前馈必填、验收可留空并沿用整体终态条件；
- 验收条件是否可观察、是否含可执行信号与明确去向；
- 全局转向条件 R1–R6（正常终止/异常终止/修正/重试/重新规划/升级）
  是否依次齐全、R3–R6 是否保留括号标签并用 = 或 ：定义；
- 五段是否各司其职：是什么是否包含输入/输出与调用方式，为什么写清
  受益者/场景/问题/价值，约束只写边界与硬约束且不写转向去向，
  规则只写整体规则与最佳实践且不写转向去向，跨章节是否有明显重复；
- C 检查是否写明核对约束与规则（触碰约束→R2；违反规则→R3 或 R6）
  并记录事前判断与实际结果的偏差；
- 资源引用是否存在、是否在“是什么”的“工具/资源”（表格行或列表行）中列出，
  以及是否存在未引用文件；兼容 Windows 反斜杠/绝对路径；
- 是否残留模板占位符（跳过 fenced code block）；
- 正文是否超过 500 行 / 约 5000 token 的拐点；正文未超但含 frontmatter 的
  总 token 超限时发 WARN；
- --check-scripts 时对 scripts/**/*.py 做 ast.parse 语法检查，不执行脚本。

注意：本脚本是结构烟雾测试，不替代对语义质量的人工判断。

用法:
    python validate_skill.py <技能目录> [更多技能目录...]
    python validate_skill.py <技能目录> --strict
    python validate_skill.py <技能目录> --check-scripts
    python validate_skill.py . --check-own-frontmatter
    python validate_skill.py <技能目录> --allow-no-description
    python validate_skill.py --self-test

退出码:
    0 通过（可能有警告）
    1 有错误，或使用 --strict 时存在警告
    2 技能目录或 SKILL.md 无法读取（含非 UTF-8）
"""

import argparse
import ast
import contextlib
import io
import re
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REQUIRED_H2 = ("是什么", "为什么", "怎么做")
REQUIRED_H3 = ("流程", "约束", "规则")
REQUIRED_PLATFORM_FRONTMATTER = (
    ("version", "版本号"),
    ("display_name", "中文展示名"),
    ("display_name_en", "英文展示名"),
    ("description_zh", "中文描述"),
    ("description_en", "英文描述"),
    ("author", "作者/合作方"),
)
OUTPUT_MARKERS = ("产出", "输出", "交付", "Produces", "Output", "Deliverable")
VAGUE_STEERING_DESTINATIONS = (
    "停",
    "继续",
    "看情况",
    "视情况",
    "再说",
    "略",
    "无",
)
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
QUOTED_RE = re.compile(r"[“\"]([^”\"]{2,})[”\"]")
VAGUE_WORDS = (
    "做好",
    "合理",
    "尽量",
    "视情况",
    "酌情",
    "适当",
    "差不多",
    "良好",
    "优秀",
)
RESOURCE_RE = re.compile(
    r"(?:assets|references|scripts)/[^\s`\"'“”‘’（）()、，。；：:,]+"
)
PLACEHOLDER_MARKERS = ("{{", "}}", "TODO", "TBD", "待补充")
EXCLUSION_MARKERS = ("不用于", "不适用", "不要用于", "不处理", "禁止用于")
TRIGGER_MARKERS = ("适用于", "用于", "触发", "当用户", "需要")
WHEN_MARKERS = ("当用户", "当需要", "时使用", "时调用")
SENSOR_SIGNAL_MARKERS = (
    "退出码",
    "存在",
    "非空",
    "为空",
    "包含",
    "不含",
    "计数",
    "全部",
    "≥",
    ">=",
    "≤",
    "<=",
    "==",
    "不超过",
    "至少",
    "至多",
    "无冲突",
    "字段",
)
SENSOR_SIGNAL_PATTERNS = (
    re.compile(r"\d+\s*[-~～至到]\s*\d+"),
    re.compile(r"\d+\s*(?:个|条|项|字|行|份|次|步|字段|文件|目录)"),
    re.compile(r"[<>≤≥]=?\s*\d+"),
)
CORRECTION_MARKERS = (
    "修正",
    "重跑",
    "重新验收",
    "回到",
    "自纠正",
    "停止",
    "升级",
)
FLOW_COLUMNS = ("关键任务", "依赖", "前馈", "行动", "验收条件", "转向条件")
LOOP_LABELS = (
    ("前馈", "Guides"),
    ("行动", "Action"),
    ("验收条件", "Sensors"),
    ("转向条件", "Steering"),
)
FREEDOM_RE = re.compile(r"自由度\s*[：:]\s*(低|中|高)")
FREEDOM_REQUIRED = {
    "低": ("前馈", "行动", "验收条件", "转向条件"),
    "中": ("前馈", "验收条件", "转向条件"),
    "高": ("前馈",),
}
TASK_NUM_RE = re.compile(r"^\s*(\d+)\s*[.、]")
OVERALL_STATE_RE = re.compile(
    r"^\s*(?:\*\*)?整体终态条件(?:\*\*)?\s*[：:]\s*(.*)$"
)
PHASE_PATTERNS = (
    ("P 计划", re.compile(r"^\s*(?:\*\*)?P\s*计划(?:\*\*)?\s*$")),
    ("D 执行", re.compile(r"^\s*(?:\*\*)?D\s*执行(?:\*\*)?\s*$")),
    ("C 检查", re.compile(r"^\s*(?:\*\*)?C\s*检查(?:\*\*)?\s*$")),
    ("A 改进", re.compile(r"^\s*(?:\*\*)?A\s*改进(?:\*\*)?\s*$")),
)
GLOBAL_STEERING_RE = re.compile(
    r"^\s*(?:\*\*)?全局转向条件(?:\*\*)?\s*(?:[（(][^）)]*[）)])?\s*[：:]"
)
GLOBAL_STEERING_LEGACY_RE = re.compile(
    r"^\s*(?:\*\*)?全局转向规则(?:\*\*)?\s*[：:]"
)
STEERING_BRANCHES = (
    ("R1", "正常终止", ""),
    ("R2", "异常终止", ""),
    ("R3", "修正", "内层"),
    ("R4", "重试", "内层"),
    ("R5", "重新规划", "回外层 P"),
    ("R6", "升级", "跳出双层循环"),
)
STEERING_DESTINATION_RE = re.compile(r"(?:→|->)\s*R[1-6]")
BLANK_CELL_VALUES = ("", "-", "—", "无", "略", "留空", "（留空）", "(留空)")
BENEFICIARY_MARKERS = (
    "用户",
    "团队",
    "开发",
    "测试",
    "作者",
    "角色",
    "谁",
    "受益",
)
SCENARIO_MARKERS = (
    "场景",
    "触发",
    "新增",
    "修改",
    "评审",
    "交接",
    "进入",
    "开始前",
    "使用时",
)
PROBLEM_MARKERS = (
    "问题",
    "痛点",
    "失败",
    "代价",
    "风险",
    "返工",
    "蔓延",
    "失控",
    "负担",
    "模糊",
)
VALUE_MARKERS = (
    "可预测",
    "一致",
    "可维护",
    "可复用",
    "可监控",
    "安全",
    "可用",
    "扩展",
    "性能",
    "成本",
    "效率",
    "质量",
    "准确",
    "稳定",
    "完整",
    "正交",
    "单一",
    "追溯",
    "降低",
    "提升",
    "减少",
    "避免",
    "复用",
)
SOFT_CONSTRAINT_WORDS = ("建议", "尽量", "最好", "酌情", "视情况")

MAX_LINES = 500
MAX_TOKENS = 5000


@dataclass
class Report:
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def note(self, message: str) -> None:
        self.notes.append(message)


@dataclass
class Heading:
    level: int
    title: str
    index: int
    line_no: int


@dataclass
class Table:
    header: List[str]
    rows: List[Tuple[List[str], int]]
    line_no: int


@dataclass
class FlowResult:
    steps: int = 0
    guides_ok: bool = False
    action_ok: bool = False
    sensors_ok: bool = False
    steering_cells_ok: bool = False
    global_steering_ok: bool = False


def strip_yaml_comment(value: str) -> str:
    """剥离引号外的行内注释；# 前必须是空白，避免截断 foo#bar。"""
    quote: Optional[str] = None
    for index, char in enumerate(value):
        if quote:
            if char == quote:
                quote = None
            continue
        if char in "\"'":
            quote = char
            continue
        if char == "#" and (index == 0 or value[index - 1].isspace()):
            return value[:index].rstrip()
    return value


def is_block_scalar(value: str) -> bool:
    return bool(re.fullmatch(r"[|>][+-]?\d*", value.strip()))


def parse_frontmatter(lines: List[str]) -> Tuple[Dict[str, str], int]:
    """解析 YAML frontmatter，返回（字段，正文起始行号）。

    只覆盖本规范用到的 YAML 子集：键值、引号、行内注释和块标量。
    """
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, 0

    data: Dict[str, str] = {}
    current: Optional[str] = None
    index = 1
    while index < end:
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if line[:1].isspace() and current:
            data[current] = (data[current] + " " + line.strip()).strip()
            index += 1
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            value = strip_yaml_comment(value.strip()).strip()
            current = key
            if is_block_scalar(value):
                block: List[str] = []
                index += 1
                while index < end and (
                    not lines[index].strip() or lines[index][:1].isspace()
                ):
                    block.append(lines[index])
                    index += 1
                data[key] = textwrap.dedent("\n".join(block)).strip("\n")
                current = None
                continue
            data[key] = value.strip("\"'")
        index += 1
    return data, end + 1


def parse_headings(lines: List[str]) -> List[Heading]:
    headings: List[Heading] = []
    in_fence = False
    for index, line in enumerate(lines):
        if re.match(r"^\s*(```|~~~)", line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append(
                Heading(
                    level=len(match.group(1)),
                    title=match.group(2).strip(),
                    index=index,
                    line_no=index + 1,
                )
            )
    return headings


def section_lines(
    lines: List[str], headings: List[Heading], heading: Heading, stop_level: int
) -> List[str]:
    """返回章节正文：从标题下一行到下一个同级或更高级标题之间。"""
    end = len(lines)
    for other in headings:
        if other.index > heading.index and other.level <= stop_level:
            end = other.index
            break
    return lines[heading.index + 1:end]


def meaningful_lines(lines: List[str]) -> List[str]:
    result: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("<!--"):
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            continue
        result.append(stripped)
    return result


def iter_unfenced(lines: List[str]):
    """逐行产出 fenced code block 之外的内容。"""
    in_fence = False
    for line in lines:
        if re.match(r"^\s*(```|~~~)", line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield line


def count_numbered(lines: List[str]) -> int:
    return sum(
        1 for line in iter_unfenced(lines)
        if re.match(r"^\s*\d+[.、]\s+\S", line)
    )


def estimate_tokens(text: str) -> int:
    """粗略估算 token：中文按 1 字 1 token，其余非空白字符按 4 字 1 token。"""
    chinese = len(re.findall(r"[一-鿿]", text))
    rest = len(re.sub(r"[一-鿿\s]", "", text))
    return chinese + (rest + 3) // 4


def split_row(line: str) -> List[str]:
    """按 GFM 规则切分表格行：竖线前奇数个反斜杠表示转义。"""
    stripped = line.strip()
    if not stripped:
        return []
    cells: List[str] = []
    buf: List[str] = []
    index = 0
    length = len(stripped)
    if stripped[0] == "|":
        index = 1
    while index < length:
        char = stripped[index]
        if char == "\\":
            count = 0
            while index < length and stripped[index] == "\\":
                count += 1
                index += 1
            buf.append("\\" * count)
            if index < length and stripped[index] == "|":
                if count % 2 == 1:
                    buf.append("|")
                else:
                    cells.append("".join(buf).strip())
                    buf = []
                index += 1
            continue
        if char == "|":
            cells.append("".join(buf).strip())
            buf = []
            index += 1
            continue
        buf.append(char)
        index += 1
    if buf:
        cells.append("".join(buf).strip())
    return cells


def is_separator(line: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return False
    cells = split_row(stripped)
    if not cells:
        return False
    return all(
        re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells
    )


def parse_tables(lines: List[str], base_line_no: int) -> List[Table]:
    tables: List[Table] = []
    index = 0
    in_fence = False
    while index < len(lines):
        if re.match(r"^\s*(```|~~~)", lines[index]):
            in_fence = not in_fence
            index += 1
            continue
        if in_fence:
            index += 1
            continue
        if (
            lines[index].strip().startswith("|")
            and index + 1 < len(lines)
            and is_separator(lines[index + 1])
        ):
            header = split_row(lines[index])
            rows: List[Tuple[List[str], int]] = []
            row_index = index + 2
            while (
                row_index < len(lines)
                and lines[row_index].strip().startswith("|")
            ):
                rows.append(
                    (split_row(lines[row_index]), base_line_no + row_index)
                )
                row_index += 1
            tables.append(
                Table(header=header, rows=rows, line_no=base_line_no + index)
            )
            index = row_index
        else:
            index += 1
    return tables


def column_index(header: List[str], keyword: str) -> Optional[int]:
    """按括号前的精确列名匹配，避免“不做什么”命中“做什么”。"""
    for index, name in enumerate(header):
        base = re.split(r"[（(]", name.strip(), 1)[0].strip()
        if base == keyword:
            return index
    return None


def cell(row: List[str], index: Optional[int]) -> str:
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def has_observable_signal(text: str) -> bool:
    return any(marker in text for marker in SENSOR_SIGNAL_MARKERS) or any(
        pattern.search(text) for pattern in SENSOR_SIGNAL_PATTERNS
    )


def is_blank_cell(text: str) -> bool:
    """判断单元格是否视为留空（含“沿用整体终态条件”）。"""
    stripped = text.strip()
    if stripped in BLANK_CELL_VALUES:
        return True
    return "沿用整体终态条件" in stripped


def extract_dependency_refs(text: str) -> List[int]:
    # 先去掉括号内说明，避免把“无（共 2 个输入）”里的注释数字当成依赖编号
    cleaned = re.sub(r"[（(][^）)]*[）)]", "", text)
    return [int(match) for match in re.findall(r"\d+", cleaned)]


def check_global_steering_rules(
    lines: List[str],
    table: Table,
    first_line_no: int,
    report: Report,
) -> bool:
    """检查关键任务表之后是否有全局转向条件，并检查 R1–R6 六类分支。"""
    steer_index = next(
        (
            index
            for index, line in enumerate(lines)
            if GLOBAL_STEERING_RE.match(line)
        ),
        None,
    )
    if steer_index is None:
        if any(GLOBAL_STEERING_LEGACY_RE.match(line) for line in lines):
            report.error(
                "### 流程 旧段名“全局转向规则”已废弃，请改为"
                "“全局转向条件（表内转向条件留空时沿用）：”并列出 R1–R6"
            )
        else:
            report.error(
                "### 流程 缺少“全局转向条件（表内转向条件留空时沿用）：”段"
            )
        return False

    table_end_index = max(
        (line_no for _, line_no in table.rows), default=table.line_no
    ) - first_line_no
    if steer_index <= table_end_index:
        report.error("### 流程 全局转向条件必须写在关键任务表之后")
        return False

    remainder = GLOBAL_STEERING_RE.sub("", lines[steer_index]).strip()
    block_lines: List[str] = [remainder] if remainder else []
    for line in lines[steer_index + 1:]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#") or re.match(
            r"^\*\*[^*]+\*\*\s*$", stripped
        ):
            break
        block_lines.append(stripped)
    block_text = "\n".join(block_lines)
    if not block_text.strip():
        report.error("### 流程 全局转向条件段为空")
        return False

    ok = True
    last_index = -1
    for code, name, label in STEERING_BRANCHES:
        display = f"{name}（{label}）" if label else name
        pattern = re.compile(rf"{code}\s*{re.escape(name)}")
        matched_at = next(
            (
                idx
                for idx, line in enumerate(block_lines)
                if pattern.search(line)
            ),
            None,
        )
        if matched_at is None:
            report.error(
                f"### 流程 全局转向条件缺少 {code} {display}"
                "（应依次包含 R1 正常终止、R2 异常终止、R3 修正（内层）、"
                "R4 重试（内层）、R5 重新规划（回外层 P）、"
                "R6 升级（跳出双层循环））"
            )
            ok = False
            continue
        matched_line = block_lines[matched_at]
        if matched_at < last_index:
            report.error(
                "### 流程 全局转向条件 R1–R6 顺序错误，应依次为 "
                "R1 正常终止 → R2 异常终止 → R3 修正（内层）→ "
                "R4 重试（内层）→ R5 重新规划（回外层 P）→ "
                "R6 升级（跳出双层循环）"
            )
            ok = False
        last_index = max(last_index, matched_at)
        if label:
            compact_line = re.sub(r"\s+", "", matched_line)
            compact_label = re.sub(r"\s+", "", label)
            if compact_label not in compact_line:
                report.error(
                    f"### 流程 全局转向条件 {code} {name} "
                    f"未标注“（{label}）”"
                )
                ok = False
        match = pattern.search(matched_line)
        tail = matched_line[match.end():] if match else ""
        parts = re.split(r"[：:=]", tail, maxsplit=1)
        definition = parts[1].strip() if len(parts) > 1 else ""
        if len(definition) < 2:
            report.warn(
                f"### 流程 全局转向条件 {code} {name} 未定义处理方式"
                "（缺“：”或内容）"
            )
    return ok


def check_flow(
    lines: List[str], first_line_no: int, report: Report
) -> FlowResult:
    result = FlowResult()
    tables = parse_tables(lines, first_line_no)

    def has_columns(candidate: Table, names) -> bool:
        return all(
            column_index(candidate.header, name) is not None for name in names
        )

    table: Optional[Table] = next(
        (
            candidate
            for candidate in tables
            if has_columns(candidate, FLOW_COLUMNS)
        ),
        None,
    )
    if table is None:
        legacy = next(
            (
                candidate
                for candidate in tables
                if column_index(candidate.header, "运转步骤") is not None
                or column_index(candidate.header, "做什么") is not None
            ),
            None,
        )
        if legacy is not None:
            report.error(
                "### 流程 流程表仍是旧版“运转步骤/做什么”列名，请改为"
                "“关键任务 | 依赖 | 前馈（Guides） | 行动（Action） | "
                "验收条件（Sensors） | 转向条件（Steering）”"
            )
            return result
        table = next(
            (
                candidate
                for candidate in tables
                if column_index(candidate.header, "验收条件") is not None
            ),
            None,
        )

    if table is None:
        report.error(
            "### 流程 未找到包含“关键任务、依赖、前馈、行动、验收条件、"
            "转向条件”列的流程表"
        )
        return result

    duplicate_headers = [
        name for name in set(table.header) if table.header.count(name) > 1
    ]
    if duplicate_headers:
        report.error(
            "### 流程 表头列名重复：" + "、".join(sorted(duplicate_headers))
        )

    indices: Dict[str, Optional[int]] = {
        name: column_index(table.header, name) for name in FLOW_COLUMNS
    }

    label_ok = {
        "Guides": True,
        "Action": True,
        "Sensors": True,
        "Steering": True,
    }
    for column, label in LOOP_LABELS:
        index = indices[column]
        if index is None:
            report.error(f"### 流程 表头缺少“{column}”列")
            label_ok[label] = False
        elif label.lower() not in table.header[index].lower():
            report.error(
                f"### 流程 表头“{column}”未标注对应环节“{label}”"
                f"（应写成“{column}（{label}）”），缺标注不通过"
            )
            label_ok[label] = False

    for column in ("关键任务", "依赖"):
        if indices[column] is None:
            report.error(f"### 流程 表头缺少“{column}”列")

    seen: Dict[int, str] = {}
    for column in FLOW_COLUMNS:
        index = indices[column]
        if index is None:
            continue
        if index in seen:
            report.error(
                f"### 流程 列“{seen[index]}”与“{column}”指向同一列"
                "（六列必须互不相同，不能用合并列）"
            )
        else:
            seen[index] = column

    result.global_steering_ok = check_global_steering_rules(
        lines, table, first_line_no, report
    )

    table_start = table.line_no - first_line_no
    table_end = max(
        (line_no for _, line_no in table.rows), default=table.line_no
    ) - first_line_no

    overall_pos: Optional[int] = None
    overall_text = ""
    for index, line in enumerate(lines):
        match = OVERALL_STATE_RE.match(line)
        if match:
            overall_pos = index
            overall_text = match.group(1).strip()
            if not overall_text:
                for later in range(index + 1, len(lines)):
                    nxt = lines[later].strip()
                    if not nxt:
                        continue
                    if (
                        nxt.startswith("|")
                        or nxt.startswith("#")
                        or nxt.startswith("**")
                    ):
                        break
                    overall_text = nxt
                    break
            break
    if overall_pos is None:
        report.error(
            "### 流程 缺少“整体终态条件：……”（写在 P 计划下、关键任务表前）"
        )
    elif not overall_text:
        report.error("### 流程 “整体终态条件”为空")
    elif overall_pos > table_start:
        report.warn("### 流程 整体终态条件应写在关键任务表之前")

    phase_positions: Dict[str, int] = {}
    for label, pattern in PHASE_PATTERNS:
        pos = next(
            (
                index
                for index, line in enumerate(lines)
                if pattern.match(line)
            ),
            None,
        )
        if pos is None:
            report.error(f"### 流程 缺少阶段标记“**{label}**”")
        else:
            phase_positions[label] = pos
    if (
        "P 计划" in phase_positions
        and phase_positions["P 计划"] > table_start
    ):
        report.error("### 流程 “P 计划”应写在关键任务表之前")
    for label in ("D 执行", "C 检查", "A 改进"):
        if label in phase_positions and phase_positions[label] <= table_end:
            report.error(f"### 流程 “{label}”应写在关键任务表之后")
    found_order = [
        phase_positions[label]
        for label, _ in PHASE_PATTERNS
        if label in phase_positions
    ]
    if found_order != sorted(found_order):
        report.error(
            "### 流程 阶段顺序错误，应为：P 计划 → D 执行 → C 检查 → A 改进"
        )

    steer_pos = next(
        (
            index
            for index, line in enumerate(lines)
            if GLOBAL_STEERING_RE.match(line)
        ),
        None,
    )

    def phase_block(label: str, next_labels: Tuple[str, ...]) -> str:
        start = phase_positions.get(label)
        if start is None:
            return ""
        ends = [
            phase_positions[other]
            for other in next_labels
            if other in phase_positions and phase_positions[other] > start
        ]
        if steer_pos is not None and steer_pos > start:
            ends.append(steer_pos)
        end = min(ends) if ends else len(lines)
        return "\n".join(lines[start + 1:end])

    if "C 检查" in phase_positions:
        c_text = phase_block("C 检查", ("A 改进",))
        if c_text.strip() and "偏差" not in c_text:
            report.warn(
                "### 流程 C 检查 未写明记录事前判断与实际结果的偏差"
            )
        if c_text.strip() and (
            "约束" not in c_text or "规则" not in c_text
        ):
            report.warn(
                "### 流程 C 检查 未写明核对约束与规则"
                "（触碰约束→R2；违反规则→R3 或 R6）"
            )
    if "A 改进" in phase_positions:
        a_text = phase_block("A 改进", ())
        if a_text.strip() and "人工核实" not in a_text and "静默" not in a_text:
            report.warn(
                "### 流程 A 改进 未写明回灌修订须人工核实、不能静默修改"
            )

    if not table.rows:
        report.error("### 流程 关键任务表没有数据行")
        result.steps = 0
        return result
    if not all(indices[name] is not None for name in FLOW_COLUMNS):
        result.steps = len(table.rows)
        return result

    guides_ok = label_ok["Guides"]
    action_ok = label_ok["Action"]
    sensors_ok = label_ok["Sensors"]
    steering_cells_ok = label_ok["Steering"]

    tasks: List[dict] = []
    for cells, line_no in table.rows:
        task_cell = cell(cells, indices["关键任务"])
        dep_cell = cell(cells, indices["依赖"])
        guides = cell(cells, indices["前馈"])
        action = cell(cells, indices["行动"])
        criteria = cell(cells, indices["验收条件"])
        steering = cell(cells, indices["转向条件"])

        if not task_cell:
            report.error(f"关键任务表第 {line_no} 行“关键任务”为空")
            guides_ok = False
            continue
        match = TASK_NUM_RE.match(task_cell)
        number: Optional[int] = None
        if not match:
            report.error(
                f"关键任务表第 {line_no} 行关键任务应以编号开头："
                f"{task_cell[:30]}"
            )
            guides_ok = False
        else:
            number = int(match.group(1))

        freedom_match = FREEDOM_RE.search(task_cell)
        level = freedom_match.group(1) if freedom_match else "中"
        if not freedom_match:
            report.error(
                f"关键任务表第 {line_no} 行未标注（自由度：低/中/高）："
                f"{task_cell[:30]}"
            )
            guides_ok = False

        if not dep_cell:
            report.error(
                f"关键任务表第 {line_no} 行“依赖”为空（无则写“无”）"
            )
            guides_ok = False

        required = FREEDOM_REQUIRED[level]
        for column, value in (
            ("前馈", guides),
            ("行动", action),
            ("验收条件", criteria),
            ("转向条件", steering),
        ):
            if is_blank_cell(value):
                if column in required:
                    report.error(
                        f"关键任务表第 {line_no} 行“{column}”为空"
                        f"（自由度：{level} 时必填）"
                    )
                    if column == "前馈":
                        guides_ok = False
                    elif column == "行动":
                        action_ok = False
                    elif column == "验收条件":
                        sensors_ok = False
                    else:
                        steering_cells_ok = False
                continue
            if column == "验收条件":
                if len(value) < 8:
                    report.warn(
                        f"关键任务表第 {line_no} 行“验收条件”过短，"
                        f"可能无法观察：{value}"
                    )
                vague = [word for word in VAGUE_WORDS if word in value]
                if vague:
                    report.warn(
                        f"关键任务表第 {line_no} 行“验收条件”含不可判定词 "
                        + "、".join(vague)
                        + "，请改为可观察标准"
                    )
                if not has_observable_signal(value):
                    report.warn(
                        f"关键任务表第 {line_no} 行“验收条件”未出现可执行信号"
                        "（退出码/存在/非空/计数/包含/≥/≤ 等），"
                        "请补充可机器判断的标准"
                    )
            elif column == "转向条件":
                destinations = re.split(r"→|->", value)
                if len(destinations) < 2:
                    report.warn(
                        f"关键任务表第 {line_no} 行“转向条件”缺少明确去向："
                        f"{value}"
                    )
                else:
                    destination = destinations[-1].strip("。；; ")
                    if not re.fullmatch(r"\d+", destination) and (
                        len(destination) < 2
                        or destination in VAGUE_STEERING_DESTINATIONS
                    ):
                        report.warn(
                            f"关键任务表第 {line_no} 行“转向条件”未给出明确去向："
                            f"{value}"
                        )
        tasks.append(
            {
                "line_no": line_no,
                "number": number,
                "dep_cell": dep_cell,
            }
        )

    numbers = [t["number"] for t in tasks if t["number"] is not None]
    duplicates = sorted({n for n in numbers if numbers.count(n) > 1})
    if duplicates:
        report.error(
            "关键任务编号重复：" + "、".join(str(n) for n in duplicates)
        )
    number_set = set(numbers)
    graph: Dict[int, List[int]] = {}
    for item in tasks:
        number = item["number"]
        if number is None:
            continue
        refs = extract_dependency_refs(item["dep_cell"])
        if not refs:
            if "无" not in item["dep_cell"]:
                report.error(
                    f"关键任务表第 {item['line_no']} 行“依赖”应写“无”"
                    f"或任务编号：{item['dep_cell']}"
                )
                guides_ok = False
            graph[number] = []
            continue
        valid_refs: List[int] = []
        for ref in refs:
            if ref == number:
                report.error(
                    f"关键任务表第 {item['line_no']} 行“依赖”不能依赖自身：{ref}"
                )
                guides_ok = False
            elif ref not in number_set:
                report.error(
                    f"关键任务表第 {item['line_no']} 行“依赖”引用了不存在的"
                    f"关键任务：{ref}"
                )
                guides_ok = False
            else:
                valid_refs.append(ref)
                if ref > number:
                    report.warn(
                        f"关键任务表第 {item['line_no']} 行依赖了编号更大的"
                        f"任务 {ref}"
                    )
        graph[number] = valid_refs

    def find_cycle(
        node: int, visiting: List[int], visited: set
    ) -> Optional[List[int]]:
        if node in visiting:
            return visiting[visiting.index(node):] + [node]
        if node in visited:
            return None
        visiting.append(node)
        for nxt in graph.get(node, []):
            cycle = find_cycle(nxt, visiting, visited)
            if cycle:
                return cycle
        visiting.pop()
        visited.add(node)
        return None

    visited: set = set()
    for number in sorted(graph):
        cycle = find_cycle(number, [], visited)
        if cycle:
            report.error(
                "关键任务依赖存在循环："
                + " → ".join(str(n) for n in cycle)
            )
            guides_ok = False
            break

    result.guides_ok = guides_ok
    result.action_ok = action_ok
    result.sensors_ok = sensors_ok
    result.steering_cells_ok = steering_cells_ok
    result.steps = len(table.rows)
    return result


def check_resources(
    skill_dir: Path, text: str, what_lines: List[str], report: Report
) -> None:
    normalized_text = text.replace("\\", "/")
    refs = set()
    for match in RESOURCE_RE.finditer(normalized_text):
        refs.add(match.group(0).rstrip("."))

    tool_text = "\n".join(
        line for line in what_lines if "工具/资源" in line
    ).replace("\\", "/")

    for ref in sorted(refs):
        if not (skill_dir / ref).exists():
            report.error(f"资源引用不存在：{ref}")
        elif ref not in tool_text:
            report.warn(
                f"资源未在“是什么”的“工具/资源”中列出：{ref}"
            )

    for sub in ("assets", "references", "scripts"):
        directory = skill_dir / sub
        if not directory.is_dir():
            continue
        for file in sorted(directory.rglob("*")):
            if not file.is_file():
                continue
            if "__pycache__" in file.parts or file.suffix in (".pyc", ".pyo"):
                continue
            rel = file.relative_to(skill_dir).as_posix()
            if rel not in refs:
                report.error(f"资源文件未被正文引用：{rel}")


def check_scripts(skill_dir: Path, report: Report) -> None:
    """只做 Python 语法检查，不执行目标脚本、不写 .pyc。"""
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.is_dir():
        return
    for path in sorted(scripts_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(skill_dir).as_posix()
        try:
            source = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            report.warn(f"脚本不是 UTF-8，跳过语法检查：{rel}")
            continue
        except OSError as exc:
            report.warn(f"无法读取脚本，跳过语法检查：{rel}：{exc}")
            continue
        try:
            ast.parse(source, filename=str(path))
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", "?")
            message = getattr(exc, "msg", str(exc))
            report.error(f"脚本语法错误：{rel}:{line}: {message}")


def normalize_fragment(text: str) -> str:
    text = re.sub(r"^\s*(?:[-*+]|\d+[.、])\s+", "", text.strip())
    return re.sub(r"[`*_#\s]", "", text)


def line_fragments(line: str) -> List[str]:
    """把一行拆成可比较的片段；表格行按单元格拆，跳过表头分隔行。"""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return []
    if stripped.startswith("|"):
        if is_separator(stripped):
            return []
        fragments = []
        for cell_text in split_row(stripped):
            norm = normalize_fragment(cell_text)
            if len(norm) >= 12:
                fragments.append(norm)
        return fragments
    norm = normalize_fragment(stripped)
    return [norm] if len(norm) >= 8 else []


def check_duplicate_lines(
    section_contents: Dict[str, List[str]], report: Report
) -> None:
    normalized: Dict[str, set] = {}
    for label, lines in section_contents.items():
        for line in iter_unfenced(lines):
            for norm in line_fragments(line):
                normalized.setdefault(norm, set()).add(label)
    for norm, labels in normalized.items():
        if len(labels) > 1:
            report.warn(
                "章节重复表述（"
                + "、".join(sorted(labels))
                + "）："
                + norm[:40]
            )


def check_what_section(lines: List[str], report: Report) -> None:
    text = "\n".join(lines)
    if not any(marker in text for marker in ("要素", "连接关系", "角色")):
        report.note("## 是什么 建议以要素与连接关系为主（见参考文档“五段分工”）")
    if "调用方式" not in text:
        report.warn(
            "## 是什么 缺少“调用方式”要素"
            "（模型自动触发 / 用户显式调用）"
        )


def check_why_section(lines: List[str], report: Report) -> None:
    text = "\n".join(lines)
    if not text.strip():
        return
    for label, markers in (
        ("受益者（帮谁）", BENEFICIARY_MARKERS),
        ("场景（时间/空间）", SCENARIO_MARKERS),
        ("问题或代价", PROBLEM_MARKERS),
        ("价值维度", VALUE_MARKERS),
    ):
        if not any(marker in text for marker in markers):
            report.warn(f"## 为什么 未说明{label}")


def check_constraints(lines: List[str], report: Report) -> None:
    text = "\n".join(lines).strip()
    if text in ("无", "无。"):
        return
    soft = [word for word in SOFT_CONSTRAINT_WORDS if word in text]
    if soft:
        report.warn(
            "### 约束 含软性措辞 "
            + "、".join(soft)
            + "；硬约束留在约束，建议移到规则"
        )
    if "边界" not in text:
        report.warn("### 约束 未写明“边界”（哪些代价不能用来换取结果）")
    if "硬约束" not in text:
        report.warn("### 约束 未写明“硬约束”（无条件执行的整体限制）")
    if STEERING_DESTINATION_RE.search(text):
        report.warn(
            "### 约束 含转向去向（→R2 等）；约束只写边界与硬约束，"
            "核对与去向写在 C 检查与全局转向条件"
        )


def check_description(
    description: str, report: Report, allow_no_description: bool
) -> None:
    if not description:
        if allow_no_description:
            report.note(
                "未提供 description：已按 --allow-no-description 放行；"
                "请确认正文写明 /技能名 调用方式与原因"
            )
        else:
            report.error(
                "frontmatter 缺少 description；除目标运行时明确支持"
                "无 description 的用户调用外，description 必填"
            )
        return

    if len(description) < 20:
        report.warn(
            f"description 仅 {len(description)} 字，可能缺少触发场景或边界"
        )
    exclusion_positions = [
        description.find(marker)
        for marker in EXCLUSION_MARKERS
        if marker in description
    ]
    boundary = (
        min(exclusion_positions)
        if exclusion_positions
        else len(description)
    )
    trigger_part = description[:boundary]
    exclusion_part = description[boundary:]
    if not any(marker in trigger_part for marker in TRIGGER_MARKERS):
        report.warn(
            "description 触发部分未出现“当用户/适用于/用于/触发”等"
            "触发说明（排除句里的“用于”不算）"
        )
    elif not any(marker in trigger_part for marker in WHEN_MARKERS):
        report.note(
            "description 可进一步用“当用户提到……”写具体触发短语"
        )
    if not any(marker in exclusion_part for marker in EXCLUSION_MARKERS):
        report.warn("description 未写明“不要用于/不适用”等排除范围")
    else:
        segments = [
            segment
            for segment in re.split(r"[、，,；;]", exclusion_part)
            if len(segment.strip("。 ")) >= 2
        ]
        if len(segments) < 2:
            report.warn(
                "description 排除场景不足 2 个；"
                "请用“、/，/；”列出至少 2 个不应触发场景"
            )
    if not any(marker in trigger_part for marker in OUTPUT_MARKERS):
        report.warn(
            "description 未写产出（产出/输出/交付）；"
            "请在触发短语之后、排除边界之前写清产出"
        )
    quoted = QUOTED_RE.findall(trigger_part)
    if len(quoted) < 3:
        report.warn(
            "description 具体触发短语不足 3 个；"
            "建议用引号列出“当用户说……”的短语（排除句里的引号不算）"
        )
    if len(description) > 1024:
        report.warn(
            f"description 长度 {len(description)} 超过 1024 字符，"
            "可能被运行时截断"
        )


def validate(
    skill_dir: Path,
    strict: bool,
    allow_no_description: bool = False,
    check_own_frontmatter: bool = False,
    check_scripts_requested: bool = False,
) -> int:
    report = Report()

    try:
        skill_dir = Path(skill_dir).resolve()
    except OSError:
        skill_dir = Path(skill_dir)

    if not skill_dir.is_dir():
        print(f"[ERROR] 技能目录不存在：{skill_dir}")
        return 2
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        print(f"[ERROR] 缺少 SKILL.md：{skill_md}")
        return 2
    try:
        text = skill_md.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        print(f"[ERROR] 文件不是 UTF-8 编码，无法读取：{skill_md}：{exc}")
        return 2
    except OSError as exc:
        print(f"[ERROR] 无法读取文件：{skill_md}：{exc}")
        return 2

    lines = text.splitlines()
    headings = parse_headings(lines)
    frontmatter, body_start = parse_frontmatter(lines)
    body_lines = lines[body_start:]
    body_text = "\n".join(body_lines)
    front_text = "\n".join(lines[:body_start])
    line_count = len(body_lines)
    estimated_tokens = estimate_tokens(body_text)
    total_tokens = estimate_tokens(text)
    front_tokens = estimate_tokens(front_text)

    print("=" * 60)
    print(f"技能校验: {skill_dir}")
    print("-" * 60)

    name = frontmatter.get("name", "")
    description = frontmatter.get("description", "")
    if not name:
        report.error("frontmatter 缺少 name")
    elif not KEBAB_RE.fullmatch(name):
        report.error(f"name 不是小写 kebab-case：{name}")
    elif skill_dir.name != name:
        report.error(f"目录名“{skill_dir.name}”与 name“{name}”不一致")

    if check_own_frontmatter:
        for key, label in REQUIRED_PLATFORM_FRONTMATTER:
            if not frontmatter.get(key, "").strip():
                report.error(f"frontmatter 缺少平台字段 {label}（{key}）")
    version = frontmatter.get("version", "").strip()
    if version and not SEMVER_RE.fullmatch(version):
        report.warn(f"version 不是语义化版本（如 1.0.0）：{version}")

    check_description(description, report, allow_no_description)

    unfenced_text = "\n".join(iter_unfenced(lines))
    markers = [
        marker for marker in PLACEHOLDER_MARKERS if marker in unfenced_text
    ]
    if markers:
        report.error("存在未替换的模板占位：" + "、".join(markers))

    h1s = [heading for heading in headings if heading.level == 1]
    if not h1s:
        report.error("缺少文档标题：# 技能名")
    elif len(h1s) > 1:
        report.error(
            "一级标题只能有一个（文档标题）："
            + "、".join(heading.title for heading in h1s)
        )

    title_heading = h1s[0] if h1s else None
    if title_heading is not None and name and title_heading.title != name:
        report.error(
            f"文档标题“{title_heading.title}”与 name“{name}”不一致"
        )
    h2s = [
        heading
        for heading in headings
        if heading.level == 2
        and (title_heading is None or heading.index > title_heading.index)
    ]
    h2_titles = [heading.title for heading in h2s]

    for required in REQUIRED_H2:
        if required not in h2_titles:
            report.error(f"缺少二级标题：## {required}")
        occurrences = h2_titles.count(required)
        if occurrences > 1:
            report.error(
                f"## {required} 出现 {occurrences} 次，必须恰好 1 次"
            )

    positions = [
        h2_titles.index(required)
        for required in REQUIRED_H2
        if required in h2_titles
    ]
    if len(positions) == len(REQUIRED_H2) and positions != sorted(positions):
        report.error(f"二级标题顺序错误，应为：{' → '.join(REQUIRED_H2)}")

    extras = [title for title in h2_titles if title not in REQUIRED_H2]
    if extras:
        report.warn("存在固定结构之外的二级标题：" + "、".join(extras))

    how = next((heading for heading in h2s if heading.title == "怎么做"), None)
    if how is not None:
        how_end = len(lines)
        for other in headings:
            if other.index > how.index and other.level <= 2:
                how_end = other.index
                break
        h3s = [
            heading
            for heading in headings
            if heading.level == 3 and how.index < heading.index < how_end
        ]
        h3_titles = [heading.title for heading in h3s]

        for required in REQUIRED_H3:
            if required not in h3_titles:
                report.error(f"## 怎么做 下缺少三级标题：### {required}")
            occurrences = h3_titles.count(required)
            if occurrences > 1:
                report.error(
                    f"## 怎么做 下 ### {required} 出现 {occurrences} 次，"
                    "必须恰好 1 次"
                )

        h3_positions = [
            h3_titles.index(required)
            for required in REQUIRED_H3
            if required in h3_titles
        ]
        if (
            len(h3_positions) == len(REQUIRED_H3)
            and h3_positions != sorted(h3_positions)
        ):
            report.error(
                f"三级标题顺序错误，应为：{' → '.join(REQUIRED_H3)}"
            )

        h3_extras = [title for title in h3_titles if title not in REQUIRED_H3]
        if h3_extras:
            report.warn(
                "## 怎么做 下存在固定结构之外的三级标题："
                + "、".join(h3_extras)
            )
    else:
        h3s = []
        h3_titles = []

    def find_h2(title: str) -> Optional[Heading]:
        return next((heading for heading in h2s if heading.title == title), None)

    section_contents: Dict[str, List[str]] = {}
    what_content: List[str] = []
    what = find_h2("是什么")
    if what is None:
        pass
    else:
        content = section_lines(lines, headings, what, 2)
        what_content = content
        section_contents["是什么"] = content
        if not meaningful_lines(content):
            report.error("## 是什么 为空")
        joined = "\n".join(content)
        for keyword in ("输入", "输出"):
            if keyword not in joined:
                report.warn(f"## 是什么 未说明“{keyword}”")
        check_what_section(content, report)

    why = find_h2("为什么")
    if why is not None:
        content = section_lines(lines, headings, why, 2)
        section_contents["为什么"] = content
        if not meaningful_lines(content):
            report.error("## 为什么 为空")
        check_why_section(content, report)

    flow = next(
        (heading for heading in h3s if heading.title == "流程"), None
    )
    flow_result = FlowResult()
    if flow is not None:
        content = section_lines(lines, headings, flow, 3)
        section_contents["流程"] = content
        if not meaningful_lines(content):
            report.error("### 流程 为空")
        if not any(
            marker in "\n".join(content) for marker in CORRECTION_MARKERS
        ):
            report.warn("### 流程 未写明验收失败后的修正/重验闭环")
        flow_result = check_flow(content, flow.line_no + 1, report)

    constraints = next(
        (heading for heading in h3s if heading.title == "约束"), None
    )
    if constraints is not None:
        content = section_lines(lines, headings, constraints, 3)
        section_contents["约束"] = content
        if not meaningful_lines(content):
            report.error("### 约束 为空（没有则写“无”）")
        check_constraints(content, report)

    rules = next(
        (heading for heading in h3s if heading.title == "规则"), None
    )
    if rules is not None:
        content = section_lines(lines, headings, rules, 3)
        section_contents["规则"] = content
        if not meaningful_lines(content):
            report.error("### 规则 为空（没有则写“无”）")
        numbered = count_numbered(content)
        if numbered:
            report.warn(
                f"### 规则 含 {numbered} 条编号项；"
                "规则应使用横杠列表（流程步骤保留编号）"
            )
        if STEERING_DESTINATION_RE.search("\n".join(content)):
            report.warn(
                "### 规则 含转向去向（→R3 等）；规则只写整体规则与最佳实践，"
                "核对与去向写在 C 检查与全局转向条件"
            )

    check_duplicate_lines(section_contents, report)

    check_resources(skill_dir, text, what_content, report)
    if check_scripts_requested:
        check_scripts(skill_dir, report)

    if line_count > MAX_LINES:
        report.warn(
            f"正文 {line_count} 行，超过 {MAX_LINES} 行拐点；"
            "先查四环节缺失与膨胀，再给出拆分结论并复验"
        )
    if estimated_tokens > MAX_TOKENS:
        report.warn(
            f"正文约 {estimated_tokens} token，超过 {MAX_TOKENS} token 拐点；"
            "先查四环节，再给出拆分结论并复验"
        )
    elif total_tokens > MAX_TOKENS:
        report.warn(
            f"总计约 {total_tokens} token（含 frontmatter），"
            f"超过 {MAX_TOKENS} token 拐点；请一并考虑 frontmatter 的上下文成本"
        )

    phases = {
        "Guides": flow_result.guides_ok,
        "Action": flow_result.action_ok,
        "Sensors": flow_result.sensors_ok,
        "Steering": (
            flow_result.steering_cells_ok
            and flow_result.global_steering_ok
        ),
    }
    phase_score = sum(1 for value in phases.values() if value)
    missing_phases = [
        name for name, value in phases.items() if not value
    ]

    for message in report.errors:
        print(f"[ERROR] {message}")
    for message in report.warnings:
        print(f"[WARN]  {message}")
    for message in report.notes:
        print(f"[NOTE]  {message}")

    print("-" * 60)
    h2_found = sum(1 for required in REQUIRED_H2 if required in h2_titles)
    h3_found = sum(1 for required in REQUIRED_H3 if required in h3_titles)
    print(
        f"固定结构: H1={len(h1s)} / H2={h2_found}/{len(REQUIRED_H2)} / "
        f"H3={h3_found}/{len(REQUIRED_H3)}    关键任务: {flow_result.steps} 个"
    )
    print(
        f"正文: {line_count} 行 / 约 {estimated_tokens} token    "
        f"frontmatter: {body_start} 行 / 约 {front_tokens} token"
    )
    phase_line = (
        f"总计: {len(lines)} 行 / 约 {total_tokens} token    "
        f"四环节: {phase_score}/{len(phases)}"
    )
    if missing_phases:
        phase_line += "（缺 " + "、".join(missing_phases) + "）"
    print(phase_line)
    print(f"错误: {len(report.errors)}    警告: {len(report.warnings)}")

    if report.errors:
        print("结论: 不通过，请修正 ERROR 后重试")
        return 1
    if strict and report.warnings:
        print("结论: --strict 模式下存在警告，视为不通过")
        return 1
    print(
        "结论: 通过"
        if not report.warnings
        else "结论: 通过（请逐条判断 WARN）"
    )
    return 0


SELF_TEST_SKILL = """---
name: demo
description: 当用户说“创建技能”“写个技能”“评审技能”时使用；产出技能目录与评审报告；不要用于执行任务A，也不要用于执行任务B
version: 1.0.0
---

# demo

## 是什么

| 要素 | 说明 |
| --- | --- |
| 输入 | 用户请求 |
| 输出 | 技能目录与报告 |
| 角色 | 作者与评审者 |
| 调用方式 | 模型自动触发 |
| 工具/资源 | 无 |
| 状态 | 待处理 → 已交付 |

**连接关系**：请求 → 技能定义 → 交付

## 为什么

帮团队把可复用做法固化成技能

- **场景**：新建或修改技能时
- **问题**：没有统一结构，过程不可复现
- **价值**：可预测、可维护

## 怎么做

先填“是什么、为什么”，再定“约束、规则”，然后按 P→D→C→A 推进

### 流程

将要素和连接关系组成一个稳定可靠智能的运转飞轮

**P 计划**

整体终态条件：目标技能通过校验且报告已交付

| 关键任务 | 依赖 | 前馈（Guides） | 行动（Action） | 验收条件（Sensors） | 转向条件（Steering） |
| --- | --- | --- | --- | --- | --- |
| 1. 准备（自由度：中） | 无 | 读输入 | 读取输入 | 目标文件存在且非空 | 通过→2；不通过→R3 修正 |
| 2. 执行（自由度：低） | 1 | 按脚本执行 | 运行脚本 | 脚本退出码 0 且输出非空 | 通过→3；不通过→R4 重试 |
| 3. 校验（自由度：中） | 2 | 检查结果 | 检查结果 | 错误 0，计数 ≥1 | 通过→4；不通过→R3 修正 |
| 4. 交付（自由度：高） | 3 | 交付结果 | 输出报告 |  | 通过→R1 正常终止 |

**D 执行**

按依赖顺序推进关键任务：依赖满足后执行行动，每个任务内部走内层操控循环

**C 检查**

对照整体终态条件做整体验收，并核对约束与规则（触碰约束→R2；违反规则→R3 或 R6），记录事前判断与实际结果的偏差

**A 改进**

整体通过则交付并总结；偏差回灌修订须人工核实，不能静默修改；未通过按全局转向条件路由

全局转向条件（表内转向条件留空时沿用）：

- R1 正常终止：交付并结束
- R2 异常终止：停止并列出待确认问题
- R3 修正（内层）：最小修正后重验，或违反规则但可最小修正时最小修正后重验
- R4 重试（内层）：换法重试
- R5 重新规划（回外层 P）：回到 P 修正关键任务表与整体终态条件
- R6 升级（跳出双层循环）：停止并升级给人，或违反规则且无法自行修正时停止并升级

### 约束

边界与硬约束：边界是哪些代价不能用来换取结果，硬约束是无条件执行的整体限制

- 边界：不写密钥
- 边界：不覆盖未确认内容
- 硬约束：不引入第三方依赖
- 硬约束：不跳过失败步骤

### 规则

- 规则一：保持单一职责
- 规则二：命名使用 kebab-case
- 规则三：流程每步有验收
- 规则四：资源按需引用
- 规则五：交付前运行校验
"""


def _self_test_run(
    text_or_builder,
    extra_files=None,
    strict=False,
    **validate_kwargs,
):
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir) / "demo"
        root.mkdir()
        for relative, content in (extra_files or {}).items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        text = (
            text_or_builder(root)
            if callable(text_or_builder)
            else text_or_builder
        )
        data = text.encode("utf-8") if isinstance(text, str) else text
        (root / "SKILL.md").write_bytes(data)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = validate(root, strict, **validate_kwargs)
        return code, output.getvalue()


def run_self_tests() -> int:
    results = []

    def check(
        name,
        text_or_builder,
        expect_errors=None,
        expect_warnings=None,
        contains=None,
        code=None,
        extra_files=None,
        strict=False,
        **validate_kwargs,
    ):
        try:
            actual_code, output = _self_test_run(
                text_or_builder,
                extra_files=extra_files,
                strict=strict,
                **validate_kwargs,
            )
        except Exception as exc:  # noqa: BLE001 - self-test reports crashes
            results.append((name, False, f"exception: {exc!r}"))
            return
        actual_errors = output.count("[ERROR]")
        actual_warnings = output.count("[WARN]")
        ok = True
        if code is not None and actual_code != code:
            ok = False
        if expect_errors is not None and actual_errors != expect_errors:
            ok = False
        if expect_warnings is not None and actual_warnings != expect_warnings:
            ok = False
        if contains is not None and contains not in output:
            ok = False
        results.append((name, ok, output if not ok else ""))

    base = SELF_TEST_SKILL
    base_desc = (
        "当用户说“创建技能”“写个技能”“评审技能”时使用；"
        "产出技能目录与评审报告；不要用于执行任务A，也不要用于执行任务B"
    )
    header = (
        "| 关键任务 | 依赖 | 前馈（Guides） | 行动（Action） | "
        "验收条件（Sensors） | 转向条件（Steering） |"
    )
    steering_block = (
        "- R1 正常终止：交付并结束\n"
        "- R2 异常终止：停止并列出待确认问题\n"
        "- R3 修正（内层）：最小修正后重验，或违反规则但可最小修正时最小修正后重验\n"
        "- R4 重试（内层）：换法重试\n"
        "- R5 重新规划（回外层 P）：回到 P 修正关键任务表与整体终态条件\n"
        "- R6 升级（跳出双层循环）：停止并升级给人，或违反规则且无法自行修正时停止并升级\n"
    )

    check("valid-baseline", base, expect_errors=0, expect_warnings=0, code=0)
    check(
        "valid-inline-comment",
        base.replace("version: 1.0.0", "version: 1.0.0  # 初始版本"),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-block-scalar",
        base.replace(
            "description: " + base_desc,
            "description: |\n  " + base_desc,
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-fenced-content",
        base.replace(
            header,
            "```markdown\n"
            + header
            + "\n| --- | --- | --- | --- | --- | --- |\n"
            "| 0. 示例（自由度：低） | 无 | 示例 | 示例 | 示例 | 示例 |\n"
            "```\n\n"
            + header,
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-escaped-pipe",
        base.replace(
            "目标文件存在且非空", r"命令 \| grep 退出码 0"
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-interfering-table",
        base.replace(
            header,
            "| 模式 | 验收条件 |\n| --- | --- |\n| 新建 | 结构完整 |\n\n"
            + header,
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-windows-absolute-path",
        lambda root: base.replace(
            "| 工具/资源 | 无 |",
            "| 工具/资源 | "
            + str((root / "scripts" / "run.py")).replace("/", "\\")
            + " |",
        ),
        extra_files={"scripts/run.py": "print('ok')\n"},
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-own-frontmatter",
        base.replace(
            "version: 1.0.0",
            "version: 1.0.0\n"
            "display_name: 演示\ndisplay_name_en: Demo\n"
            "description_zh: 演示技能\ndescription_en: Demo skill\n"
            "author: tester",
        ),
        check_own_frontmatter=True,
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-high-freedom-blank",
        base.replace(
            "| 4. 交付（自由度：高） | 3 | 交付结果 | 输出报告 |  | "
            "通过→R1 正常终止 |",
            "| 4. 交付（自由度：高） | 3 | 交付结果 |  |  |  |",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-placeholder-in-fence",
        base + "\n```text\n{{模板占位}}\n```\n",
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    what_table = (
        "| 要素 | 说明 |\n"
        "| --- | --- |\n"
        "| 输入 | 用户请求 |\n"
        "| 输出 | 技能目录与报告 |\n"
        "| 角色 | 作者与评审者 |\n"
        "| 调用方式 | 模型自动触发 |\n"
        "| 工具/资源 | 无 |\n"
        "| 状态 | 待处理 → 已交付 |"
    )
    what_bullets = (
        "- 输入：用户请求\n"
        "- 输出：技能目录与报告\n"
        "- 角色：作者与评审者\n"
        "- 调用方式：模型自动触发\n"
        "- 工具/资源：`scripts/run.py`\n"
        "- 状态：待处理 → 已交付"
    )
    check(
        "valid-resource-bullet",
        base.replace(what_table, what_bullets),
        extra_files={"scripts/run.py": "print('ok')\n"},
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-dependency-note",
        base.replace(
            "| 1. 准备（自由度：中） | 无 |",
            "| 1. 准备（自由度：中） | 无（共 2 个输入） |",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )

    check(
        "valid-medium-action-blank",
        base.replace(
            "| 读输入 | 读取输入 | 目标文件存在且非空 |",
            "| 读输入 |  | 目标文件存在且非空 |",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-single-task",
        lambda _root: "\n".join(
            line
            for line in base.splitlines()
            if not line.startswith(("| 2. ", "| 3. ", "| 4. "))
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-two-constraints",
        base.replace("- 边界：不覆盖未确认内容\n", "").replace(
            "- 硬约束：不跳过失败步骤\n", ""
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-no-constraints",
        base.replace(
            "边界与硬约束：边界是哪些代价不能用来换取结果，"
            "硬约束是无条件执行的整体限制\n\n"
            "- 边界：不写密钥\n"
            "- 边界：不覆盖未确认内容\n"
            "- 硬约束：不引入第三方依赖\n"
            "- 硬约束：不跳过失败步骤",
            "无",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-no-rules",
        base.replace(
            "- 规则一：保持单一职责\n"
            "- 规则二：命名使用 kebab-case\n"
            "- 规则三：流程每步有验收\n"
            "- 规则四：资源按需引用\n"
            "- 规则五：交付前运行校验",
            "无",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-one-rule",
        base.replace(
            "- 规则二：命名使用 kebab-case\n"
            "- 规则三：流程每步有验收\n"
            "- 规则四：资源按需引用\n"
            "- 规则五：交付前运行校验\n",
            "",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "valid-two-why-bullets",
        base.replace(
            "- **问题**：没有统一结构，过程不可复现\n"
            "- **价值**：可预测、可维护",
            "- **问题与价值**：没有问题，可预测、可维护",
        ),
        expect_errors=0,
        expect_warnings=0,
        code=0,
    )
    check(
        "defect-empty-why",
        base.replace(
            "帮团队把可复用做法固化成技能\n\n"
            "- **场景**：新建或修改技能时\n"
            "- **问题**：没有统一结构，过程不可复现\n"
            "- **价值**：可预测、可维护",
            "",
        ),
        expect_errors=1,
        contains="## 为什么 为空",
        code=1,
    )

    check(
        "defect-no-description",
        base.replace("description: " + base_desc + "\n", ""),
        expect_errors=1,
        contains="缺少 description",
        code=1,
    )
    check(
        "defect-trigger-boundary",
        base.replace(
            base_desc,
            "产出X；不要用于“清洗数据”“去重数据”“格式转换”",
        ),
        expect_errors=0,
        contains="触发部分",
        code=0,
    )
    check(
        "defect-no-output",
        base.replace(
            base_desc,
            "当用户说“创建技能”“写个技能”“评审技能”时使用；"
            "不要用于执行任务A，也不要用于执行任务B",
        ),
        expect_errors=0,
        contains="未写产出",
        code=0,
    )
    check(
        "defect-single-exclusion",
        base.replace(
            base_desc,
            "当用户说“创建技能”“写个技能”“评审技能”时使用；"
            "产出技能目录与评审报告；不要用于执行任务A",
        ),
        expect_errors=0,
        contains="排除场景不足",
        code=0,
    )
    check(
        "defect-weak-steering",
        base.replace("通过→2；不通过→R3 修正", "失败就停"),
        expect_errors=0,
        contains="缺少明确去向",
        code=0,
    )
    check(
        "defect-vague-arrow",
        base.replace("通过→2；不通过→R3 修正", "失败→停"),
        expect_errors=0,
        contains="未给出明确去向",
        code=0,
    )
    check(
        "defect-negated-branches",
        base.replace(steering_block, "- 以上分支均省略\n"),
        expect_errors=6,
        contains="全局转向条件缺少 R1 正常终止",
        code=1,
    )
    check(
        "defect-missing-r5",
        base.replace(
            "- R5 重新规划（回外层 P）："
            "回到 P 修正关键任务表与整体终态条件\n",
            "",
        ),
        expect_errors=1,
        contains="缺少 R5 重新规划",
        code=1,
    )
    check(
        "defect-legacy-steering",
        base.replace(
            "全局转向条件（表内转向条件留空时沿用）：",
            "全局转向规则：",
        ),
        expect_errors=1,
        contains="旧段名",
        code=1,
    )
    check(
        "defect-legacy-flow-header",
        base.replace(
            header,
            "| 运转步骤（Guides） | 做什么（Action） | "
            "验收条件（Sensors） | 转向条件（Steering） |",
        ),
        expect_errors=1,
        contains="旧版",
        code=1,
    )
    check(
        "defect-missing-overall-state",
        base.replace("整体终态条件：目标技能通过校验且报告已交付\n", ""),
        expect_errors=1,
        contains="缺少“整体终态条件",
        code=1,
    )
    check(
        "defect-missing-phase",
        base.replace(
            "**D 执行**\n\n"
            "按依赖顺序推进关键任务：依赖满足后执行行动，"
            "每个任务内部走内层操控循环\n\n",
            "",
        ),
        expect_errors=1,
        contains="缺少阶段标记“**D 执行**”",
        code=1,
    )
    check(
        "defect-missing-freedom",
        base.replace("1. 准备（自由度：中）", "1. 准备"),
        expect_errors=1,
        contains="未标注（自由度：低/中/高）",
        code=1,
    )
    check(
        "defect-invalid-dependency",
        base.replace(
            "| 2. 执行（自由度：低） | 1 |",
            "| 2. 执行（自由度：低） | 9 |",
        ),
        expect_errors=1,
        contains="不存在的关键任务：9",
        code=1,
    )
    check(
        "defect-dependency-cycle",
        base.replace(
            "| 1. 准备（自由度：中） | 无 |",
            "| 1. 准备（自由度：中） | 2 |",
        ),
        expect_errors=1,
        contains="依赖存在循环",
        code=1,
    )
    check(
        "defect-low-freedom-blank",
        base.replace(
            "| 按脚本执行 | 运行脚本 |",
            "| 按脚本执行 | — |",
        ),
        expect_errors=1,
        contains="“行动”为空",
        code=1,
    )
    check(
        "defect-missing-column",
        base.replace(header, header.replace("| 依赖 |", "| 前置 |")),
        expect_errors=1,
        contains="表头缺少“依赖”列",
        code=1,
    )
    check(
        "defect-merged-columns",
        base.replace(
            header,
            header.replace(
                "验收条件（Sensors） | 转向条件（Steering）",
                "验收条件（Sensors）/转向条件（Steering）",
            ),
        ),
        expect_errors=1,
        contains="缺少“转向条件”列",
        code=1,
    )
    check(
        "defect-unlabeled-guides",
        base.replace(header, header.replace("前馈（Guides）", "前馈")),
        expect_errors=1,
        contains="未标注对应环节“Guides”",
        code=1,
    )
    check(
        "defect-duplicate-h2",
        base.replace(
            "## 为什么",
            "## 是什么\n\n重复章节\n\n## 为什么",
        ),
        expect_errors=1,
        contains="出现 2 次",
        code=1,
    )
    check(
        "defect-missing-call",
        base.replace("| 调用方式 | 模型自动触发 |\n", ""),
        expect_errors=0,
        contains="缺少“调用方式”",
        code=0,
    )
    check(
        "defect-resource-output-only",
        base.replace(
            "| 输出 | 技能目录与报告 |",
            "| 输出 | 见 scripts/run.py |",
        ),
        extra_files={"scripts/run.py": "print('ok')\n"},
        expect_errors=0,
        contains="工具/资源",
        code=0,
    )
    check(
        "defect-check-scripts",
        base.replace(
            "| 工具/资源 | 无 |",
            "| 工具/资源 | `scripts/broken.py` |",
        ),
        extra_files={"scripts/broken.py": "def broken(:\n"},
        check_scripts_requested=True,
        expect_errors=1,
        contains="脚本语法错误",
        code=1,
    )
    check(
        "valid-allow-no-description",
        base.replace("description: " + base_desc + "\n", ""),
        allow_no_description=True,
        expect_errors=0,
        expect_warnings=0,
        contains="已按 --allow-no-description 放行",
        code=0,
    )
    check(
        "defect-own-frontmatter-missing",
        base.replace(
            "version: 1.0.0",
            "version: 1.0.0\n"
            "display_name: 演示\n"
            "description_zh: 演示技能\ndescription_en: Demo skill\n"
            "author: tester",
        ),
        check_own_frontmatter=True,
        expect_errors=1,
        contains="缺少平台字段",
        code=1,
    )
    check(
        "defect-constraint-soft",
        base.replace("- 边界：不写密钥", "- 建议尽量不写密钥"),
        expect_errors=0,
        contains="软性措辞",
        code=0,
    )
    check(
        "defect-c-no-constraint-check",
        base.replace(
            "并核对约束与规则（触碰约束→R2；违反规则→R3 或 R6）",
            "",
        ),
        expect_errors=0,
        contains="核对约束与规则",
        code=0,
    )
    check(
        "defect-self-dependency",
        base.replace(
            "| 2. 执行（自由度：低） | 1 |",
            "| 2. 执行（自由度：低） | 2 |",
        ),
        expect_errors=1,
        contains="不能依赖自身",
        code=1,
    )
    check(
        "defect-a-no-human-check",
        base.replace(
            "整体通过则交付并总结；偏差回灌修订须人工核实，不能静默修改；未通过按全局转向条件路由",
            "整体通过则交付并总结；未通过按全局转向条件路由",
        ),
        expect_errors=0,
        contains="人工核实",
        code=0,
    )
    check(
        "defect-total-tokens",
        base.replace(
            "version: 1.0.0",
            "version: 1.0.0\ndescription_zh: " + "字" * 5000,
        ),
        expect_errors=0,
        contains="总计约",
        code=0,
    )
    check(
        "defect-constraint-steering",
        base.replace("- 边界：不写密钥", "- 边界：不写密钥（触碰→R2）"),
        expect_errors=0,
        expect_warnings=1,
        contains="约束 含转向去向",
        code=0,
    )
    check(
        "defect-rule-steering",
        base.replace(
            "- 规则一：保持单一职责", "- 规则一：保持单一职责（违反→R3）"
        ),
        expect_errors=0,
        expect_warnings=1,
        contains="规则 含转向去向",
        code=0,
    )
    check(
        "defect-steering-order",
        base.replace(
            "- R1 正常终止：交付并结束\n"
            "- R2 异常终止：停止并列出待确认问题\n",
            "- R2 异常终止：停止并列出待确认问题\n"
            "- R1 正常终止：交付并结束\n",
        ),
        expect_errors=1,
        contains="顺序错误",
        code=1,
    )
    check(
        "defect-r3-unlabeled",
        base.replace("- R3 修正（内层）：", "- R3 修正："),
        expect_errors=1,
        contains="未标注",
        code=1,
    )
    check(
        "defect-rules-numbered",
        base.replace("- 规则一：保持单一职责", "1. 规则一：保持单一职责"),
        expect_errors=0,
        expect_warnings=1,
        contains="横杠列表",
        code=0,
    )
    check(
        "defect-name-mismatch",
        base.replace("name: demo", "name: other").replace("# demo", "# other"),
        expect_errors=1,
        expect_warnings=0,
        contains="不一致",
        code=1,
    )
    check(
        "defect-dead-resource",
        base,
        extra_files={"references/dead.md": "x"},
        expect_errors=1,
        expect_warnings=0,
        contains="未被正文引用",
        code=1,
    )
    check(
        "defect-h2-order",
        base.replace("## 是什么", "## TMP")
        .replace("## 为什么", "## 是什么")
        .replace("## TMP", "## 为什么"),
        expect_errors=1,
        contains="二级标题顺序错误",
        code=1,
    )
    check(
        "defect-strict-warn",
        base.replace("| 调用方式 | 模型自动触发 |\n", ""),
        strict=True,
        expect_errors=0,
        expect_warnings=1,
        code=1,
    )
    check(
        "defect-non-utf8",
        base.encode("utf-8") + b"\xff\xfe",
        expect_errors=1,
        contains="不是 UTF-8",
        code=2,
    )

    with tempfile.TemporaryDirectory() as temp_dir:
        missing_out = io.StringIO()
        with contextlib.redirect_stdout(missing_out):
            missing_code = validate(Path(temp_dir) / "missing", False)
        results.append(
            (
                "exit-2-missing-dir",
                missing_code == 2 and "技能目录不存在" in missing_out.getvalue(),
                missing_out.getvalue(),
            )
        )
        empty_dir = Path(temp_dir) / "empty"
        empty_dir.mkdir()
        no_skill_out = io.StringIO()
        with contextlib.redirect_stdout(no_skill_out):
            no_skill_code = validate(empty_dir, False)
        results.append(
            (
                "exit-2-missing-skill",
                no_skill_code == 2
                and "缺少 SKILL.md" in no_skill_out.getvalue(),
                no_skill_out.getvalue(),
            )
        )

    passed = sum(1 for _, ok, _ in results if ok)
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        if not ok and detail:
            print(detail)
    print(f"self-test: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1

def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验团队技能的结构、触发、四环节与体积。"
    )
    parser.add_argument(
        "paths", nargs="*", help="技能目录路径（包含 SKILL.md）"
    )
    parser.add_argument(
        "--strict", action="store_true", help="存在警告时也返回非零退出码"
    )
    parser.add_argument(
        "--allow-no-description",
        action="store_true",
        help="允许目标技能没有 description（仅用于明确支持用户显式调用的运行时）",
    )
    parser.add_argument(
        "--check-own-frontmatter",
        action="store_true",
        help="额外检查本技能自己的平台专属字段（只对本技能启用）",
    )
    parser.add_argument(
        "--check-scripts",
        action="store_true",
        help="对 scripts/**/*.py 做只读语法检查（ast.parse，不执行脚本）",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="运行校验器内嵌回归夹具，不读取技能目录",
    )
    args = parser.parse_args()

    if args.self_test:
        return run_self_tests()
    if not args.paths:
        parser.error("缺少技能目录路径（或用 --self-test 运行内嵌夹具）")

    exit_code = 0
    for raw_path in args.paths:
        code = validate(
            Path(raw_path),
            args.strict,
            allow_no_description=args.allow_no_description,
            check_own_frontmatter=args.check_own_frontmatter,
            check_scripts_requested=args.check_scripts,
        )
        exit_code = max(exit_code, code)
        if len(args.paths) > 1:
            print()
    return exit_code


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
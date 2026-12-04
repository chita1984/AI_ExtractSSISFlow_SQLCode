"""Render SSIS task precedence constraints for Excel export."""

from __future__ import annotations

import math
import textwrap
from collections import defaultdict, deque
from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _wrapped(text: str, width: int, max_lines: int) -> list[str]:
    lines = textwrap.wrap(text, width=width) or [text]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(0, width - 3)] + "..."
    return lines


def create_execution_flow_image(
    tasks: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> BytesIO | None:
    """Create a left-to-right image of package tasks and their precedence edges."""
    nodes: list[dict[str, Any]] = []
    node_by_name: dict[str, int] = {}
    for task in tasks:
        name = str(task.get("Task") or "(unnamed task)")
        if name not in node_by_name:
            node_by_name[name] = len(nodes)
            nodes.append(task)
    if not nodes:
        return None

    successors: dict[int, list[int]] = defaultdict(list)
    indegree = [0] * len(nodes)
    resolved_edges: list[tuple[int, int, str]] = []
    for edge in edges:
        source = node_by_name.get(str(edge.get("From task", "")))
        target = node_by_name.get(str(edge.get("To task", "")))
        if source is None or target is None:
            continue
        resolved_edges.append((source, target, str(edge.get("Condition", ""))))
        successors[source].append(target)
        indegree[target] += 1

    ranks = [0] * len(nodes)
    queue = deque(index for index, degree in enumerate(indegree) if degree == 0)
    visited = 0
    while queue:
        source = queue.popleft()
        visited += 1
        for target in successors[source]:
            ranks[target] = max(ranks[target], ranks[source] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(nodes):
        ranks = [0] * len(nodes)

    layers: dict[int, list[int]] = defaultdict(list)
    for index, rank in enumerate(ranks):
        layers[rank].append(index)

    box_width, box_height = 250, 82
    margin, horizontal_gap, vertical_gap = 36, 90, 22
    width = margin * 2 + len(layers) * box_width + max(0, len(layers) - 1) * horizontal_gap
    max_layer_height = max(map(len, layers.values()))
    height = margin * 2 + max_layer_height * box_height + max(0, max_layer_height - 1) * vertical_gap
    image = Image.new("RGB", (max(width, 360), max(height, 150)), "#FFFFFF")
    draw = ImageDraw.Draw(image)
    try:
        task_font = ImageFont.truetype("arial.ttf", 15)
        type_font = ImageFont.truetype("arial.ttf", 11)
    except OSError:
        task_font = ImageFont.load_default()
        type_font = ImageFont.load_default()

    positions: dict[int, tuple[int, int]] = {}
    for rank, indexes in layers.items():
        x = margin + rank * (box_width + horizontal_gap)
        for row, index in enumerate(indexes):
            positions[index] = (x, margin + row * (box_height + vertical_gap))

    for source, target, condition in resolved_edges:
        source_x, source_y = positions[source]
        target_x, target_y = positions[target]
        start = (source_x + box_width, source_y + box_height // 2)
        end = (target_x, target_y + box_height // 2)
        draw.line((start, end), fill="#52677D", width=2)
        angle = math.atan2(end[1] - start[1], end[0] - start[0])
        arrow_length, arrow_width = 10, 5
        left = (
            end[0] - arrow_length * math.cos(angle) + arrow_width * math.sin(angle),
            end[1] - arrow_length * math.sin(angle) - arrow_width * math.cos(angle),
        )
        right = (
            end[0] - arrow_length * math.cos(angle) - arrow_width * math.sin(angle),
            end[1] - arrow_length * math.sin(angle) + arrow_width * math.cos(angle),
        )
        draw.polygon([end, left, right], fill="#52677D")
        if condition:
            middle = ((start[0] + end[0]) // 2, (start[1] + end[1]) // 2 - 9)
            bounds = draw.textbbox(middle, condition, font=type_font, anchor="mm")
            draw.rectangle(bounds, fill="#FFFFFF")
            draw.text(middle, condition, fill="#34495E", font=type_font, anchor="mm")

    for index, task in enumerate(nodes):
        x, y = positions[index]
        draw.rounded_rectangle(
            (x, y, x + box_width, y + box_height),
            radius=10,
            fill="#EAF2F8",
            outline="#4472C4",
            width=2,
        )
        name = str(task.get("Task") or "(unnamed task)")
        task_type = str(task.get("Type") or "")
        name_lines = _wrapped(name, width=31, max_lines=2)
        type_lines = _wrapped(task_type, width=38, max_lines=1) if task_type else []
        draw.multiline_text(
            (x + box_width // 2, y + box_height // 2),
            "\n".join(name_lines + type_lines),
            fill="#1F2937",
            font=task_font,
            anchor="mm",
            align="center",
            spacing=2,
        )

    image.thumbnail((2400, 1800), Image.Resampling.LANCZOS)
    output = BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    return output

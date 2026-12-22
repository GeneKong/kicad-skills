---
name: kicad-pcb-review
description: >-
  Review KiCad PCB placement, routing, copper pours, return paths, assembly
  clearance, DRC reports and schematic parity. 用于 KiCad 布局布线复核、
  铺铜与回流分析、手焊净空和图板一致性检查。
---

# KiCad PCB 复核

确认实际板文件、匹配的项目和原理图、规则文件、叠层、装配及变更阶段。识别另一个同名窗口、历史副本或同一原理图的其他板型。未保存的编辑器状态不能由磁盘文件证明。只审查时保留板文件。布局任务止于布局，已有布线和铜区不得擅自清除。

## 先检查规则覆盖

记录 KiCad 版本、板文件摘要和检查参数。把输出放在授权目录，使用新文件名。以下命令按 KiCad 10 编写，脚本路径以本技能为基准。

```sh
kicad-cli pcb drc --format json --severity-all --all-track-errors --schematic-parity --exit-code-violations -o drc.json board.kicad_pcb
python scripts/summarize_drc.py drc.json
```

- 核对 KiCad 的退出状态、诊断和当次生成的报告。发生违规时仍需读报告。缺配套原理图或板图不同名时，先确认实际加载的根图，无法建立对应关系就单列未查。保留导入板的静态填充，未经授权不重铺或保存。
- [summarize_drc.py](scripts/summarize_drc.py) 分开汇总规则、未连接和图板差异，同时显示忽略项。0 表示所读组为空且无列出的忽略项，1 表示有待核对项，2 表示格式或严重度覆盖不全。空的图板差异列表不能单独证明启用了对应检查。
- 核对网类、局部规则和排除项的命中对象。变更规则时，在副本上用合格与违规几何各测一次。保留命中规则名、位置和数值，避免为消除告警放宽全板约束。

## 再看实体几何

按[布局与铜层复核](references/board.md)逐面逐层核对。已有走线时，用能导入 `pcbnew` 的 KiCad 10 Python 运行[直线检查](scripts/inspect_tracks.py)。

```sh
python scripts/inspect_tracks.py board.kicad_pcb
```

脚本只读板，按层检查直线中心线，包含同网、焊盘内的线段。报告坐标为 KiCad 原生纳米，除以一百万得到毫米。结合 UUID 定位重复线、共线重叠、内部穿越、零长段和四个或更多方向的节点，包含支线从两侧接入未分段主线的同一点。普通 T 接与简单共端不算穿越。候选需放大复判。

返回 0 表示所查直线无候选，1 表示有候选，2 表示缺少直线、存在未处理的曲线或其他类型、或脚本无法运行。即使返回 2 也要读已生成的候选。过孔仅计数。线宽、圆弧、焊盘、庭院、文字铜及实际填充须另查。缺少 `pcbnew` 时可用板编辑器逐层复核并标明范围。

## 报告

每项写明板型、层、坐标、位号或完整网络名、触发条件、实际影响和复核方法。先列短接、断路、错脚和关键回流问题，再区分工艺疑点与可维护性建议。给出改前、改后、仍未检查的项目。板级规则、制造输出检查和实物验证各自给出结论。

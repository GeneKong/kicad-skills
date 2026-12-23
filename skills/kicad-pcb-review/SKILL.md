---
name: kicad-pcb-review
description: >-
  Review KiCad PCB placement, routing, copper pours, return paths, assembly
  clearance, DRC, schematic parity, SPICE, thermal, R/L, EMC and power integrity. 用于 KiCad 布局布线、直线和圆弧交叉、
  焊盘与庭院、蛇形线同网窄缝、磁件下穿线、跨参考面分割、实铜边缘、回流、手焊净空和图板一致性检查。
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

复核 ESD 或兼作静电防护的 TVS 时，默认选双向，优先两端可互换。按手册逐脚核对实铜、接地回流、封装标志和贴装方向。对单向件、双向但需辨向的阵列及未知项逐位号说明原因与防错措施。换型时复查正负钳位及结电容对信号质量的影响。

## 再看实体几何

布线及改版复核执行[走线专项复核](references/routing.md)。用 [check_routing.py](scripts/check_routing.py) 比较同网窄缝、磁件间隙、平行段及关键信号的实铺参考面。检查时序依据、同层约束和换层回流，记录无法自动覆盖的情况。

改板评审同时执行[PCB 五项分析](references/simulation.md)，逐项核对 SPICE 瞬态、热、寄生 R/L、EMC 风险与电源完整性。适用项实跑，缺失输入、装配条件与实测边界逐项标明。可用 [simulate_board.py](scripts/simulate_board.py) 做两版实铜的热与电阻比较。

普通异网铜间距默认至少 **0.15 mm**。布线始终先尝试更宽，优先 0.20 mm 或更大并保留原有较严要求。用 [audit_spacing.py](scripts/audit_spacing.py) 独立列出全部小于 0.15 mm 的位置。可改的先改，受限点逐项说明，限定例外对象并反向复验，详见[分区及例外流程](references/routing.md)。

同时对原板和最终保存板运行 [check_clearance.py](scripts/check_clearance.py)，复核构件对、合并铜缝、阻焊桥和开窗到孔环及异网铜的间隙。单独检查工程规则、孔距、板边和实际制造输出。

按[布局与铜层复核](references/board.md)逐面逐层核对。对每个实际交付的板文件，优先运行[全板几何检查](scripts/check_geometry.py)。在本技能目录的常规 Python 环境中安装依赖，另用 `--kicad-python` 指定能导入 `pcbnew` 的 KiCad 10 Python 解释器。如果同一解释器能导入全部依赖，可以省略该选项。

```sh
python -m pip install -r requirements.txt
python scripts/check_geometry.py board.kicad_pcb --kicad-python "/path/to/kicad/python"
```

核对输入摘要和各层覆盖数，先看 `incomplete`，再按 `by_kind` 查看 `review` 和 `info`。报告坐标以毫米计，沿用板内原点，向右和向下为正。返回 2 表示覆盖不全或执行失败，1 表示有复核候选，0 仍需阅读信息项。所有阈值都是筛选条件，按实际工艺设置。修改后在最终保存件上重跑并对照原坐标。只读检查不会重铺或保存板。

可选用 `--neck-mm` 筛选铜颈及悬伸铜。检查到内层参考面的直接回流时，同时指定 `--return-net`、`--reference` 和 `--limit-mm`。详见[覆盖与边界](references/board.md)。

## 只检查直线

只需直线复核或缺少数值库时，可用带 `pcbnew` 的 Python 直接运行[直线检查](scripts/inspect_tracks.py)。

```sh
python scripts/inspect_tracks.py board.kicad_pcb
```

脚本只读板，按层检查直线中心线，包含同网、焊盘内的线段。报告坐标为 KiCad 原生纳米，除以一百万得到毫米。结合 UUID 定位重复线、共线重叠、内部穿越、零长段和四个或更多方向的节点，包含支线从两侧接入未分段主线的同一点。普通 T 接与简单共端不算穿越。候选需放大复判。

返回 0 表示所查直线无候选，1 表示有候选，2 表示缺少直线、存在未处理的曲线或其他类型、或脚本无法运行。即使返回 2 也要读已生成的候选。过孔仅计数。线宽、圆弧、焊盘、庭院、文字铜及实际填充须另查。缺少 `pcbnew` 时可用板编辑器逐层复核并标明范围。

## 报告

每项写明板型、层、坐标、位号或完整网络名、触发条件、实际影响和复核方法。先列短接、断路、错脚和关键回流问题，再区分工艺疑点与可维护性建议。给出改前、改后、仍未检查的项目。板级规则、制造输出检查和实物验证各自给出结论。

涉及敏感区包地、泪滴、补铜或回流调整时，按[小铜皮与杂散电容](references/simulation.md)做逐片对照、频响及副作用复核。

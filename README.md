# KiCad Skills

Three independent Codex skills for KiCad 10. Check hierarchical wiring and rendered PDFs, trace changes to physical pins, inspect board geometry and reconcile fitted components with placements. The scripts run locally and print JSON. The guides are written in Chinese. Ask the agent to report in your preferred language.

三个可单独安装的 KiCad 技能，分别处理原理图、PCB 和装配核对。每个技能都包含使用说明和只读脚本。下面的示例可以直接改成自己的评审请求。

| Skill | 适合解决的问题 | 可直接使用的请求 |
| --- | --- | --- |
| [kicad-schematic-design](skills/kicad-schematic-design/SKILL.md) | 系统互联、工程注释、符号碰撞、引脚折返、网表、修订与 PDF | `用 $kicad-schematic-design 将 RevB.1 的改动并入 RevB 修订行，按确认索引出 DIFF，待复核项另出 REVIEW。` |
| [kicad-pcb-review](skills/kicad-pcb-review/SKILL.md) | 布局、布线、铺铜、回流、DRC 和图板差异 | `用 $kicad-pcb-review 只读检查这块板。按层列出交叉和重叠走线，说明回流还需要查哪些位置。` |
| [kicad-assembly-check](skills/kicad-assembly-check/SKILL.md) | 装配变体、DNP、BOM 和贴装坐标 | `用 $kicad-assembly-check 分别核对两种装配，找出漏装、多装及封装不一致的位号。` |

## Installation · 安装

Clone the repository. Copy any complete folder from `skills/` into `$CODEX_HOME/skills/`, or `~/.codex/skills/` when `CODEX_HOME` is unset. Keep the directory name and avoid overwriting an existing skill. Start a new Codex session and invoke it by name.

```sh
git clone https://github.com/GeneKong/kicad-skills.git
```

从克隆目录的 `skills/` 下选择需要的技能，连同脚本、参考资料和 `agents/` 一起复制。以默认目录为例，安装后应能找到 `~/.codex/skills/kicad-pcb-review/SKILL.md`。在新会话中输入技能名和任务即可。

## Local checks · 本地检查

Use Python 3.10+ for the XML, JSON and CSV checks. The track scanner needs a KiCad 10 Python environment with `pcbnew`. The export commands in the skill guides use `kicad-cli`. Run these examples from the repository root with your own local input paths.

```sh
python skills/kicad-schematic-design/scripts/compare_netlists.py before.xml after.xml
python skills/kicad-pcb-review/scripts/summarize_drc.py drc.json
python skills/kicad-pcb-review/scripts/inspect_tracks.py board.kicad_pcb
python skills/kicad-assembly-check/scripts/check_assembly.py fitted.csv placement.csv
```

## Geometry and drawing checks · 几何与图面检查

Install the optional dependencies in a Python 3.10+ virtual environment. The board checker uses a separate KiCad 10 Python with `pcbnew` to read the board. Replace the interpreter path, sheet name and title with the actual ones.

```sh
python -m pip install -r skills/kicad-schematic-design/requirements.txt -r skills/kicad-pcb-review/requirements.txt
python skills/kicad-schematic-design/scripts/check_sheets.py board.kicad_sch --revision-sheet "Revision History"
python skills/kicad-schematic-design/scripts/check_symbols.py board.kicad_sch
python skills/kicad-schematic-design/scripts/check_pdf.py board.pdf --overview --last-title "Revision History"
python skills/kicad-pcb-review/scripts/check_geometry.py board.kicad_pcb --kicad-python "/path/to/kicad/python"
```

- [原理图绘制与复核](skills/kicad-schematic-design/references/drawing.md) 说明如何组织首页系统连接、功能页注释和走线、末页修订记录，以及如何复核 PDF 压字和导航。同一接口的并行数据优先采用原生总线。脚本分开追踪首页的标量导线和总线，实际成员与跨页网名另用导出网表核实。
- [PCB 几何与回流](skills/kicad-pcb-review/references/board.md) 说明庭院、焊盘、双端器件间隙、圆弧、合并铜边和可选回流检查。脚本读取现有填充，不重铺或改写板文件。

| Exit | Meaning | 如何处理 |
| --- | --- | --- |
| 0 | No finding within the stated scope | 结合覆盖范围判断，继续检查手册、图面或实际装配 |
| 1 | Differences or candidates to review | 核实是预期变化、工艺例外还是真实缺陷 |
| 2 | Invalid input or incomplete coverage | 查看诊断和已产生的结果，补查缺失部分 |

These codes apply to the Python checks. Check the native KiCad commands separately. A clean comparison cannot establish electrical performance or manufacturing readiness.

例如，一块板有圆弧时，直线检查器返回 2，可用全板几何工具复查圆弧。两份装配表若都漏掉同一位号，需要从未过滤的设计清单发现。详细输入格式和限制见各技能的 `SKILL.md`。

## Revision workflow · 改版交付

[Revision and PDF guide](skills/kicad-schematic-design/references/revisions.md) covers grouping minor changes under each hardware revision, checking pin and body geometry, subsetting compatible embedded TrueType fonts and producing separate marked copies. Keep the original and both comparison inputs.

修订末页按大版本一行汇总。RevB.1、RevB.2 均并入 RevB。每次改版仍对照指定基线生成独立的实框 DIFF，自动筛查候选另出虚框 REVIEW。两者使用同一份无标注底图。需要压缩字体时先处理正常版，再生成检查报告与标注索引。命令、坐标和索引格式见[详细步骤](skills/kicad-schematic-design/references/revisions.md)。

## Tests · 测试

```sh
python -B -m unittest discover -s tests -v
```

The base suite uses the Python standard library. For the advanced suite, install both sets of optional dependencies above. No KiCad installation is needed for the synthetic tests.

```sh
python -B -m unittest discover -s tests/advanced -v
```

测试只用合成数据。真实工程、导出文件和运行结果请保存在各自的项目目录。脚本输出可能含有网名、位号和元件信息，分享前请核对内容。

## License · 许可证

[MIT License](LICENSE) © 2026 GeneKong. External dependencies retain their respective licenses.

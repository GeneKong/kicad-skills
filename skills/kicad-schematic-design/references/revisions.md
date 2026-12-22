# 修订记录、字体压缩与 PDF 标注

以下示例从本技能目录运行，使用已安装 `requirements.txt` 的 Python。实际工程文件、索引、日志和输出均保留在获准的项目目录中。示例的文件名、日期和坐标都要按本次设计替换。

## 1. 先明确大版本和差异基线

末页按硬件大版本汇总。改版图按用户指定的基线比较。两者可以使用不同的版本粒度。

| 当前图 | 末页如何记录 | 本次 DIFF 示例 |
| --- | --- | --- |
| RevB.1 | 将新增上拉并入 RevB | 以 RevB 为基线，框出新增电阻及相关说明 |
| RevB.2 | 继续更新 RevB，保留上拉并加入接口修正 | 以 RevB.1 为基线时只框出接口修正。若指定 RevB，则两项都标出 |
| RevC | 保留 RevB，新增 RevC 一行 | 以指定的上一份已确认正常版为基线 |

用[修订归并工具](../scripts/group_revisions.py)读取按日期排序的变更清单，生成可复核的行数据。下面是 `history.json` 示例。

```json
[
  {"version":"RevB","date":"2025-01-02","change":"第 2 页，调整输入范围"},
  {"version":"RevB.1","date":"2025-01-08","change":"第 2 页，增加可选上拉"},
  {"version":"RevB.2","date":"2025-01-15","change":"第 3 页，修正接口方向标注"},
  {"version":"RevC","date":"2025-02-06","change":"第 4 页，增加状态输出"}
]
```

```sh
python scripts/group_revisions.py history.json
```

工具按 `Rev` 后的字母归组，接受点分小版本及尾部 `Draft 2` 等草稿号。每行的 `changes` 合并完全相同的描述，`date` 取最新变更日期，`sources` 保留逐次版本、日期和原文，便于追溯。审阅撤销、替换、状态与原因，合并为准确的累计摘要。只把大版本写入版本列。工具不会修改源图或审批记录。

## 2. 检查符号和接线

```sh
python scripts/check_symbols.py board.kicad_sch
```

[源图检查器](../scripts/check_symbols.py) 从已保存根图递归读取子页，按实例路径、单元和图形样式选择嵌入库中的图元。普通导线和可见引脚投影到同一毫米坐标系。检查 `coverage` 中的符号、本体、可见引脚和导线数。

| 候选 | 复核办法 |
| --- | --- |
| `body_overlap` | 位号对应的图形本体包围框相交。放大查看真正相交的图元。引脚、名称与字段未并入本体范围。 |
| `wire_through_body` | 导线进入本体内部。检查电源、地符号、隐藏接点、器件实际轮廓和网表。 |
| `pin_wire_overlap` | 导线沿可见引脚同轴折返。核对脚号、方向和重合长度。仅端点接触或正交出线允许。 |

`--tolerance-mm` 默认 0.01 mm。矩形、圆、弧及折线按外包范围初筛，贝塞尔曲线按控制点包络估计。空心、凹形及非矩形图元会产生候选。隐藏脚和零长脚不做折返检查。继承未展开、缺失本体、循环引用及根目录以外的子图均需另查。脚号电气正确性、文字和引脚名称还需网表、手册及实际渲染核对。

## 3. 从正常版开始，按需缩小字体

```sh
kicad-cli sch export pdf -o raw.pdf board.kicad_sch
python scripts/subset_fonts.py raw.pdf RevB.2.pdf
```

[字体工具](../scripts/subset_fonts.py) 仅处理允许子集化、可以唯一识别且带显式 CID 到 GID 映射的 Identity-H TrueType 字体和字体集合。合并共享映射，保留字形编号，不提取外部字体文件。用户仍须核实字体使用许可。

[输出复验](../scripts/pdf_common.py) 检查页数、页幅、书签和跳转。压缩版还逐页比较可检索文字与 144 dpi 栅格结果。返回 0 表示已另存更小的文件。返回 1 表示没有适合的字体或没有缩小，原件继续作为正常版。返回 2 表示输入或复验错误。压缩不是交付前提。先选定唯一正常版，再生成后续索引。

## 4. 从同一正常版生成检查报告

```sh
python scripts/check_pdf.py RevB.2.pdf --overview --last-title "修订记录" > visual.json
python scripts/check_symbols.py board.kicad_sch --pdf RevB.2.pdf > symbols.json
```

输出为 UTF-8 JSON。读报告中的 `source_sha256` 和覆盖缺口，不能只看退出码。源图绑定要求页码从 1 连续排列且与 PDF 同序。工具核对页数及纸张尺寸，支持 A0 至 A5、Letter、Legal 及明确尺寸的自定义纸张。相同页幅和页数不能证明来自同一次导出，另核图签、页序与比例。局部导出、重新排页或缩放的版本仅用 PDF 图面报告，另查源图坐标。

## 5. 改版时出 DIFF，候选另出 REVIEW

先对比基线与现版的实物引脚、图形、器件和装配。按页列出已确认的增删、改线、选装和实质图面调整。删除项标在现版中可定位的原区域，说明旧位号去向。缺少基线或尚未确认的条目保留待处理状态，不伪造差异。若只需 REVIEW，可独立运行。

示例 `changes.json` 使用两份正常版 PDF 的 SHA-256。把下面的两个说明字符串替换成真实的 64 位十六进制摘要。可从检查报告或文件摘要工具读取。

```json
{
  "source_sha256": "当前正常版摘要",
  "baseline_sha256": "指定基线摘要",
  "changes": [
    {
      "id": "03A",
      "confirmed": true,
      "page": 3,
      "message": "修正接口方向标注",
      "box_mm": [36, 42, 82, 65]
    }
  ]
}
```

- `page` 为从 1 开始的 PDF 页序。`box_mm` 按左、上、右、下给出，原点在纸张左上角。非矩形区域可改用 `polygon_mm` 的顶点数组。编号用页码和大写字母。同一问题多处标注可复用编号和相同说明。
- 默认在标注区旁找空白放置编号。必要时用 `badge_mm` 指定矩形，建议预留 18 × 5 mm。位置不足、超界、冲突或未确认时复核索引。不要自动把候选改为已确认。
- [标注工具](../scripts/mark_pdf.py) 分别从正常版生成两份文件。DIFF 使用红色实框和 `D-03A` 一类编号，说明保留在独立索引中。REVIEW 将带位置的候选合并后画红色虚框，以 `R-03-01` 一类编号定位。线框遇到已有笔画时局部避让。仅有导航、尺寸或标题问题时没有可标区域，需读报告。

```sh
python scripts/mark_pdf.py RevB.2.pdf --baseline RevB.1.pdf --changes changes.json --review visual.json symbols.json
```

以上命令生成 `RevB.2_DIFF_vs_RevB.1.pdf` 和有候选时的 `RevB.2_REVIEW.pdf`。可单独使用 `--review visual.json`，或只传 `--baseline` 与 `--changes`。默认输出到正常版所在目录，可用 `--out-dir` 指定已有目录。拒绝覆盖文件、使用不匹配的摘要或把本工具的标注版再次当作正常版。

成功写入返回 0，无标注可写返回 1，出错或覆盖不全返回 2。部分候选无法放置时可能已生成含其他候选的 REVIEW。检查 `outputs`、`incomplete` 及原始报告。使用未加密、未签名、未旋转、无裁切且原点为零的原生底图。重新导出后重建报告和索引。

最后逐页检查正常版、DIFF 与 REVIEW 的同一区域。确认框线和编号避开节点、端口、关键文字及图签，保留原生 DNP 标志。检查每个编号、修订末页、跳转落点与未关闭项。标注操作保留原有内容和链接，不能用于脱敏或涂销敏感信息。

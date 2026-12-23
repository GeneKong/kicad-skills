---
name: kicad-assembly-check
description: >-
  Reconcile KiCad assembly variants, DNP overrides, BOM and pick-and-place
  CSV files by reference. Use for missing, unexpected or mismatched placements
  and variant cost comparisons. 用于装配变体、选焊、物料和贴装坐标核对。
---

# KiCad 装配核对

先列出裸板版本、默认装配、目标变体以及允许的位号差异。共用裸板时从同一份设计源核对装配。若铜形、钻孔或板框不同，分别确认板型和匹配的坐标文件。仅评审现有文件时不要生成新的生产资料。

## 准备一对同版输入

已获准导出时，使用 KiCad 10 的默认 CSV 字段，每种装配单独建输出目录。从根图和对应 PCB 分别导出。以下 `sample` 是虚构的装配名。用实际名称替换，默认装配则从两条命令同时移除 `--variant sample`。

```sh
kicad-cli sch export bom --variant sample --exclude-dnp -o fitted.csv board.kicad_sch
kicad-cli pcb export pos --variant sample --format csv --units mm --side both --exclude-dnp -o placement.csv board.kicad_pcb
python scripts/check_assembly.py fitted.csv placement.csv
```

确认两次导出都成功且文件属于本次运行。从本技能目录运行 [check_assembly.py](scripts/check_assembly.py)，或指定脚本绝对路径。输入为 UTF-8 逗号分隔文本。

| 文件 | 必需表头 | 输入条件 |
| --- | --- | --- |
| 实装 BOM | `Refs,Value,Footprint,Qty,DNP` | 每行一个位号，Qty 为 1，DNP 留空 |
| 贴装表 | `Ref,Val,Package,PosX,PosY,Rot,Side` | 每行一个位号，Side 为 top 或 bottom |

脚本在标准输出给出 JSON。返回 0 表示指定字段相符，1 表示有待判读的差异，2 表示输入不适用。空表、重复位号、成组数量、非有限坐标等需追溯原始导出。全手焊等合法空表需人工核对。

## 判读差异

- `bom_only` 先查手焊、后装、排除坐标、封装属性和缺失贴装。给出每个位号的安装方式。
- `placement_only` 先查排除采购的机械件、DNP 覆盖、变体选错和 PCB 未同步。保留原始清单及例外依据。
- `differences` 检查值和去掉库名前缀的封装名。对同名封装另比焊盘、实物、原点与旋转。坐标有效不代表底面镜像、方向、单位或工厂原点正确。用两侧有极性的元件和不对称定位点核验。
- 两表同时漏掉同一器件时不会产生差异。另取未过滤的设计清单，逐位号核对默认 DNP、变体的显式装或不装、BOM 排除和坐标排除。XML 中显式 `dnp=0` 会撤销默认不装。按批准的位号集合检查差异方向，包括互斥和成组选装。核对每个实际订货号和连接器配套件。

## 静电防护与装配方向

静电防护默认选双向，优先免辨向贴装。按装配、位号和完整订货号核对手册。双向钳位与能否旋转 180° 分列，只有端子等效且焊盘互换兼容才允许免辨向。阵列须逐脚核实公共端、电源、地和通道，DNP 转实装时重审。

单向件、需定向件和方向不明项均列明网络、依据、限制、反贴风险及验证办法。核对阴极带或 1 脚、丝印、装配图、坐标角度、底面镜像和首件。仅凭 BOM 与坐标一致不能确认方向。

## 需要比价时

先按工作条件、额定值、封装和可用性排除不合格方案。按用户批量汇总每个制造商和完整订货号的实装需求，合并重复位号并计入后装。无批量时明确写出估算假设，例如按 100 台。部分替换后按两种料各自的新数量重取阶梯价。计入最小订量、损耗、额外外围件和装配费用，列出来源、日期、币种、税费和缺价项。说明价格更高的方案解决了哪项必要约束。

按变体交付位号差异、确认依据、待决问题和重新导出后的结果。未经授权不下单、不发送设计和物料表。

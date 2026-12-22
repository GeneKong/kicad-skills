"""Compare KiCad XML exports by physical pin groups and component attributes."""

import argparse
import json
from xml.etree import ElementTree as ET


def component(comp):
    # 原始变体覆盖值单独保留，避免把显式取消 DNP 的 0 当成真值。
    attrs = {key: comp.findtext(key, "") for key in ("value", "footprint")}
    for field in comp.findall("fields/field"):
        if field.get("name") in {"MPN", "Manufacturer"}:
            attrs[field.get("name")] = field.text or ""
    for prop in comp.findall("property"):
        if prop.get("name") in {"dnp", "exclude_from_bom", "exclude_from_board"}:
            attrs[prop.get("name")] = prop.get("value", "1")
    for variant in comp.findall("variants/variant"):
        key = "variant:" + variant.attrib["name"]
        attrs[key] = sorted(
            (item.tag, item.attrib["name"], item.get("value", item.text or ""))
            for item in variant.iter() if item.tag in {"property", "field"}
        )
    return attrs


def read_export(path):
    root = ET.parse(path).getroot()
    parts, groups, definitions = {}, {}, {}
    if root.tag != "export":
        raise ValueError("Expected KiCad XML export")
    for comp in root.findall("components/comp"):
        ref = comp.attrib["ref"]
        if not ref.strip() or ref in parts:
            raise ValueError(f"Missing or repeated reference: {ref!r}")
        parts[ref] = component(comp)
    for net in root.findall("nets/net"):
        pins = []
        for node in net.findall("node"):
            ref, pin = node.attrib["ref"], node.attrib["pin"]
            if ref not in parts or not pin.strip() or (ref, pin) in definitions:
                raise ValueError(f"Unknown or repeated pin: {ref}.{pin}")
            definitions[ref, pin] = {k: node.get(k) for k in ("pinfunction", "pintype")}
            pins.append((ref, pin))
        if not pins:
            raise ValueError("Empty net")
        # 网络编号和节点顺序可能变化，物理脚集合才代表连接关系。
        groups[tuple(sorted(pins))] = net.attrib["name"]
    if not groups or not parts:
        raise ValueError("No components or no exported pin groups")
    return parts, groups, definitions


def describe(groups, keys):
    return [{"net": groups[k], "pins": k} for k in sorted(keys)]


def compare(before, after):
    old, a, pins_a = read_export(before)
    new, b, pins_b = read_export(after)
    changes = {
        "removed_groups": describe(a, a.keys() - b.keys()),
        "added_groups": describe(b, b.keys() - a.keys()),
        "renamed_nets": [
            {"pins": k, "before": a[k], "after": b[k]}
            for k in sorted(a.keys() & b.keys()) if a[k] != b[k]
        ],
        "pin_definitions": [
            {"pin": k, "before": pins_a[k], "after": pins_b[k]}
            for k in sorted(pins_a.keys() & pins_b.keys()) if pins_a[k] != pins_b[k]
        ],
        "components": [
            {"ref": ref, "before": old.get(ref), "after": new.get(ref)}
            for ref in sorted(old.keys() | new.keys()) if old.get(ref) != new.get(ref)
        ],
    }
    counts = [
        {"parts": len(parts), "nets": len(groups), "pins": sum(map(len, groups))}
        for parts, groups in ((old, a), (new, b))
    ]
    return {"before": counts[0], "after": counts[1], "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before")
    parser.add_argument("after")
    args = parser.parse_args()
    try:
        result = compare(args.before, args.after)
    except (OSError, ET.ParseError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return int(any(result["changes"].values()))


if __name__ == "__main__":
    raise SystemExit(main())

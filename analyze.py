from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")  # 无头环境必须；且必须在 import pyplot 之前
import matplotlib.pyplot as plt  
import numpy as np  
import pandas as pd  
from matplotlib.ticker import MultipleLocator  
from openpyxl.styles import Alignment, Font, PatternFill  

# 常量区

# 正则切分：一行日志切成 5 段：时间、级别、设备、事件、剩下的
PAT = re.compile(r"^(\S+ \S+) \[(\w+)\] dev=(\S+) event=(\S+) ?(.*)$")
# 把"剩下的"再切成 key=value 对（值可以是带引号的串）
KV = re.compile(r'(\w+)=("[^"]*"|\S+)')

# D4 验收基线。IF改代码：必须重跑核对，任何一项不符都要先查清楚再动这里。
BASELINE: Dict[str, float] = {
    "明细行数": 154,
    "明细 FAULT条数 求和": 169,
    "明细 已修复": 148,
    "明细 未修复": 6,
    "每日汇总行数": 30,
    "每日汇总 在线和": 447.40,
    "每日汇总 故障和": 169,
    "错误码表行数": 169,
    "图1 y值总和": 169,
    "图2 柱高总和": 169,
}

FIG1_NAME = "fig1_daily_faults.png"
FIG2_NAME = "fig2_code_distribution.png"

# 明细中表的列，空表时也要按这个顺序建，别让下游拿到没有列的空表
DETAIL_COLUMNS = ["事件号", "设备", "首条FAULT", "末条FAULT", "FAULT条数",
                  "收尾事件", "收尾时间", "状态", "时长(分钟)"]
# 字体设置
plt.rcParams['font.sans-serif'] = [
    'SimHei', 'Microsoft YaHei',                  # Windows
    'PingFang SC', 'Heiti SC',                    # macOS
    'Noto Sans CJK SC', 'Noto Sans SC',           # Linux Noto 简体
    'WenQuanYi Zen Hei', 'WenQuanYi Micro Hei',   # Linux 文泉驿
    'Noto Sans CJK JP',                           # 兜底（日式字形）
    'Arial Unicode MS',
]
plt.rcParams['axes.unicode_minus'] = False


# 一、解析
def parse_line(line: str) -> Optional[dict]:        # 把一行日志解析成字典，匹配不上返回None
    m = PAT.match(line)
    if not m:                       # 匹配不上就交空值，不要让它往下崩
        return None
    ts, level, dev, event, rest = m.groups()
    d = {"timestamp": ts, "level": level, "device": dev,
         "event": event, "raw_extra": rest}
    for k, v in KV.findall(rest):   # 剩下的每个 key=value
        d[k] = v.strip('"')         # 去掉值两边的引号
    return d


def to_datetime(series: pd.Series) -> pd.Series:    # 时间戳转datetime，format格式出错整列报错，用以减少错误
    try:
        return pd.to_datetime(series, format="%Y-%m-%d %H:%M:%S.%f")
    except (ValueError, TypeError):
        print("提示：时间戳不是 .%f 格式，改用自动推断（个别行可能变成 NaT)")
        return pd.to_datetime(series, errors="coerce")


def load_records(path: Path, encoding: str = "utf-8") -> pd.DataFrame:      # 读日志然后解析，再DataFrame，按（device，timestamp）排好序
    lines = path.read_text(encoding=encoding).splitlines()
    rows = [r for r in (parse_line(l) for l in lines) if r]
    print(f"日志行数 {len(lines):,}  解析行数 {len(rows):,}  未匹配 {len(lines) - len(rows):,}")
    if not rows:
        print(f"没有从 {path} 解析出任何记录，检查日志格式或 --encoding", file=sys.stderr)
        raise SystemExit(3)

    df = pd.DataFrame(rows)
    df["timestamp"] = to_datetime(df["timestamp"])

    for col in ("code", "dur", "fw", "reason"):
        if col not in df.columns:
            df[col] = pd.NA

    nat = int(df["timestamp"].isna().sum())
    if nat:
        print(f"注意：{nat} 行时间戳解析失败(NaT),已保留但会影响统计")
    df = df.sort_values(["device", "timestamp"]).reset_index(drop=True)
    return df

# 二、事件切分
def make_event(dev: str, fault_row: List[pd.Series],            # 把一盒FAULT收成一条事件记录（明细表中的一行）
               closing_row: Optional[pd.Series]) -> dict:
    first = fault_row[0]["timestamp"]        # 盒子里第一条
    last = fault_row[-1]["timestamp"]        # 盒子里最后一条

    if closing_row is None:
        event_name, event_time = None, None
    else:
        event_name = closing_row["event"]
        event_time = closing_row["timestamp"]

    return {
        "设备": dev,
        "首条FAULT": first,
        "末条FAULT": last,
        "FAULT条数": len(fault_row),
        "收尾事件": event_name,
        "收尾时间": event_time,
        "状态": "已修复" if event_name == "RECOVER" else "未修复",
        "时长(分钟)": None if event_name is None
        else round((event_time - first).total_seconds() / 60, 1),
    }


def build_events(df: pd.DataFrame) -> pd.DataFrame:             # 按设备扫一遍，连续的FAULT归一个事件，遇到非FAULT就收口
    df = df.sort_values(["device", "timestamp"]).reset_index(drop=True)
    rows = []

    for dev, g in df.groupby("device"):
        fault_row = []                       # 空盒子
        for _, r in g.iterrows():
            if r["event"] == "FAULT":
                fault_row.append(r)          # 是故障，先攒着
            elif fault_row:                  # 遇到任何非 FAULT：收口
                rows.append(make_event(dev, fault_row, r))
                fault_row = []
        if fault_row:                        # 日志结束还没收口
            rows.append(make_event(dev, fault_row, None))

    if not rows:
        print("事件数 0  FAULT条数和 0")
        print("状态 {}")
        print("条数分布 {}")
        return pd.DataFrame(columns=DETAIL_COLUMNS)

    ev = pd.DataFrame(rows)
    ev = ev.sort_values(["设备", "首条FAULT"]).reset_index(drop=True)
    ev.insert(0, "事件号", range(1, len(ev) + 1))

    print(f"事件数 {len(ev)}  FAULT条数和 {ev['FAULT条数'].sum()}")
    print(f"状态 {ev['状态'].value_counts().to_dict()}")
    print(f"条数分布 {ev['FAULT条数'].value_counts().sort_index().to_dict()}")
    return ev


def build_code_table(df: pd.DataFrame) -> pd.DataFrame:         # 错误码的明细表，只留ts/device/错误码三列，一行一个FAULT
    code = df[df["event"] == "FAULT"][["timestamp", "device", "code"]].copy()
    code.columns = ["ts", "device", "错误码"]
    code = code.sort_values(["device", "ts"]).reset_index(drop=True)
    print(f"错误码明细 {len(code)} 行  种类 {code['错误码'].nunique()}")
    return code

# 三、在线时长
def build_online_detail(df: pd.DataFrame) -> pd.DataFrame:          # BOOT——SHUTDOWN切段，跨零点按自然日拆开，未关机的段标为“未闭合”
    df = df.sort_values(["device", "timestamp"]).reset_index(drop=True)
    rows = []

    def add_segment(start, end, dev, flag):
        d = start.normalize()                       # 起点当天的 00:00
        added = False
        while d <= end:                             # <= 算到最后一天
            day_end = d + pd.Timedelta(days=1)
            seg_start = max(start, d)               # 这天从哪开始
            seg_end = min(end, day_end)             # 这天到哪结束
            hours = (seg_end - seg_start).total_seconds() / 3600
            if hours > 0:
                rows.append({"日期": d, "device": dev, "hours": hours, "未闭合": flag})
                added = True
            d = d + pd.Timedelta(days=1)
        if not added:                               # 零长度对话留痕，防止丢失未闭合标记
            rows.append({"日期": start.normalize(), "device": dev,
                         "hours": 0.0, "未闭合": flag})

    for dev, g in df.groupby("device"):
        boot_at = None                              # 上一次 BOOT 的时间
        prev_ts = None                              # 上一条记录的时间
        for _, r in g.iterrows():
            if r["event"] == "BOOT":
                if boot_at is not None:             # 上次没关机就重启 -> 收一段未闭合
                    add_segment(boot_at, prev_ts, dev, "是")
                boot_at = r["timestamp"]
            elif r["event"] == "SHUTDOWN":
                if boot_at is not None:             # 正常关机，收一段
                    add_segment(boot_at, r["timestamp"], dev, "否")
                    boot_at = None
            prev_ts = r["timestamp"]                # 每行都更新
        if boot_at is not None:                     # 日志结束了还没关机
            add_segment(boot_at, g["timestamp"].iloc[-1], dev, "是")

    online = pd.DataFrame(rows, columns=["日期", "device", "hours", "未闭合"])
    closed_h = online.loc[online["未闭合"] == "否", "hours"].sum()
    open_h = online.loc[online["未闭合"] == "是", "hours"].sum()
    print(f"在线明细 {len(online)} 行  已闭合 {closed_h:.2f}h  "
          f"未闭合 {open_h:.2f}h(下界·不进汇总)  "
          f"未闭合 {int((online['未闭合'] == '是').sum())} 行")
    return online

# 四、指标
def compute_metrics(df: pd.DataFrame) -> dict:          # # 逐设备扫一遍，算 MTTR / 单发 MTTR / 悬挂时长 / 未闭合会话 / 在线表。
    n_faults = int((df["event"] == "FAULT").sum())
    mttr: List[float] = []
    mttr_single: List[float] = []
    hanging: List[float] = []
    uptime_detail: List[dict] = []
    unclosed: List[dict] = []

    for device, group in df.groupby("device"):
        last_fault_time = None          # 这次故障开始时间
        boot_at = None                  # 这次开机时间
        fault_count = 0                 # 本轮故障条数
        prev_ts = None

        for _, row in group.iterrows():
            e = row["event"]

            if e == "BOOT":
                if boot_at is not None:                     # 上一次 BOOT 没等到 SHUTDOWN
                    unclosed.append({"设备": device, "开机时间": boot_at,
                                     "观测终点": prev_ts or boot_at,
                                     "原因": "未关机又开机"})
                boot_at = row["timestamp"]
                # BOOT 是设备生命周期边界：上一段故障到此为止。
                # 不清的话，跨重启的那次 RECOVER 会把两次开机之间的空白算进 MTTR
                last_fault_time = None
                fault_count = 0

            elif e == "FAULT":
                fault_count += 1
                if last_fault_time is None:                 # 只记首条，连续故障合并
                    last_fault_time = row["timestamp"]

            elif e == "RECOVER":
                if last_fault_time is not None:
                    delta = (row["timestamp"] - last_fault_time).total_seconds()
                    mttr.append(delta)
                    if fault_count == 1:                    # 单发口径
                        mttr_single.append(delta)
                    last_fault_time = None
                    fault_count = 0

            elif e == "SHUTDOWN":
                if last_fault_time is not None:             # 悬挂：故障到关机，未修复
                    hanging.append((row["timestamp"] - last_fault_time).total_seconds())
                    last_fault_time = None
                    fault_count = 0
                if boot_at is not None:
                    uptime_detail.append({
                        "device": device,
                        "date": row["timestamp"].date(),
                        "hour": (row["timestamp"] - boot_at).total_seconds() / 3600,
                    })
                    boot_at = None

            prev_ts = row["timestamp"]

        if boot_at is not None:                             # 日志结束还没关机
            unclosed.append({"设备": device, "开机时间": boot_at,
                             "观测终点": group["timestamp"].iloc[-1],
                             "原因": "日志结束"})

    top5 = (df.loc[df["event"] == "FAULT", "code"]
            .value_counts().head(5))
    
    # 开机次数按 BOOT 行计，不能按已关机会话计：未闭合的那次开机也是开机
    boot_count = df.loc[df["event"] == "BOOT", "device"].value_counts().to_dict()


    return {
        "n_faults": n_faults,
        "top5": top5,
        "mttr": mttr,
        "mttr_single": mttr_single,
        "hanging": hanging,
        "uptime_detail": uptime_detail,
        "unclosed": unclosed,
        "boot_count": boot_count,
    }


def print_metrics(m: dict, days: int) -> None:
    print("\n" + "=" * 62)
    print(" 指标")
    print("=" * 62)
    print(f"故障次数: {m['n_faults']} 条 FAULT 行")
    if len(m["top5"]):
        top = "  ".join(f"{k}={v}" for k, v in m["top5"].items())
        print(f"TOP5 错误码: {top}")

    mttr = pd.Series(m["mttr"]) / 60
    print(f"\nMTTR(合并连续故障）: {len(mttr)} 组  单位:分钟")
    if len(mttr):
        print(f"  均值 {mttr.mean():.1f}   中位 {mttr.median():.1f}   "
              f"P90 {mttr.quantile(0.9):.1f}   max {mttr.max():.1f}")
    else:
        print("  没有 RECOVER 收尾的故障组,MTTR 无法计算")

    single = pd.Series(m["mttr_single"]) / 60
    if len(single):
        print(f"单发口径: {len(single)} 条   均值 {single.mean():.1f}   "
              f"中位 {single.median():.1f}")

    h = pd.Series(m["hanging"]) / 60
    if len(h):
        print(f"未修复挂起: {len(h)} 段   均值 {h.mean():.1f}   中位 {h.median():.1f}   "
              f"最大 {h.max():.1f}   （下界·不计入 MTTR）")                            

    boot_cnt = m["boot_count"]
    if boot_cnt:
        idx = sorted(boot_cnt)
        # 已关机会话可能为空（全部未闭合），要兜住
        if m["uptime_detail"]:
            up = pd.DataFrame(m["uptime_detail"])
            total = up.groupby("device")["hour"].sum().reindex(idx, fill_value=0.0)
            on_days = up.groupby("device")["date"].nunique().reindex(idx, fill_value=0)
        else:
            total = pd.Series(0.0, index=idx)
            on_days = pd.Series(0, index=idx)

        table = pd.DataFrame({
            "开机次数": pd.Series(boot_cnt).reindex(idx).astype(int),
            "在线天数": on_days.astype(int),
            "总在线时长(小时)": total.round(2),
            # 日均分母用统计窗口天数，不是在线天数
            "日均在线(小时)": (total / max(days, 1)).round(2),
        })
        table.loc["总计"] = {
            "开机次数": int(table["开机次数"].sum()),
            "在线天数": days,
            "总在线时长(小时)": round(float(total.sum()), 2),
            "日均在线(小时)": round(float(total.sum()) / max(days, 1), 2),
        }
        table.index.name = "设备"
        print("\n" + table.to_string())
        print(f"注：「在线天数」= 该设备有已闭合在线的天数；总计行取统计窗口 {days} 天，"
              f"「日均」= 该行总时长 ÷ {days} 天（总计行为三台合计）。")

    unclosed = m["unclosed"]
    print(f"\n未闭合会话: {len(unclosed)} 段（下界，不计入任何在线汇总）")
    if unclosed:
        print(pd.DataFrame(unclosed).to_string(index=False))

# 五、每日汇总

# N 天 × M 台设备的骨架，填在线 / 故障 / 恢复，再转宽表
def build_daily(events: pd.DataFrame, online: pd.DataFrame,
                devices: Sequence[str], start, end) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    skel = pd.DataFrame([(d, dev) for d in days for dev in devices],
                        columns=["日期", "device"])

    # 填在线时长：同一天同一台可能有多段，sum 合并成一行
    # 只计入已闭合会话；未闭合段只是下界，单独列示，不进任何汇总
    closed = online[online["未闭合"] == "否"]
    on = closed.groupby(["日期", "device"], as_index=False)["hours"].sum()
    skel = skel.merge(on, on=["日期", "device"], how="left")
    skel["hours"] = skel["hours"].fillna(0.0)

    # 填故障数：按事件的"收尾时间"归日；收尾时间为空的（日志结束未收口）剔除
    ev = events.rename(columns={"设备": "device"}).copy()
    ev = ev.dropna(subset=["收尾时间"])

    # 加的是 FAULT 条数（1/2/3），不是事件个数
    if ev.empty:
        skel["FAULT条数"] = 0
        skel["恢复数"] = 0
    else:
        ev["日期"] = ev["收尾时间"].dt.normalize()

        f = ev.groupby(["日期", "device"], as_index=False)["FAULT条数"].sum()
        skel = skel.merge(f, on=["日期", "device"], how="left")
        skel["FAULT条数"] = skel["FAULT条数"].fillna(0).astype(int)

        # 填恢复数：已修复事件的个数
        r = (ev[ev["状态"] == "已修复"].groupby(["日期", "device"], as_index=False)
             .size().rename(columns={"size": "恢复数"}))
        skel = skel.merge(r, on=["日期", "device"], how="left")
        skel["恢复数"] = skel["恢复数"].fillna(0).astype(int)

    # 长表转宽表：reindex 把行和列固定住，缺的填 0，否则列会按设备号字母序排
    def wide(value, prefix):
        w = skel.pivot(index="日期", columns="device", values=value)
        w = w.reindex(index=days, columns=devices).fillna(0)
        w.columns = [f"{prefix}-{c}" for c in w.columns]
        return w

    daily = pd.concat([wide("hours", "在线"), wide("FAULT条数", "故障"),
                       wide("恢复数", "恢复")], axis=1)
    daily.index.name = "日期"
    daily = daily.reset_index()

    on_cols = [c for c in daily.columns if c.startswith("在线")]
    f_cols = [c for c in daily.columns if c.startswith("故障")]
    r_cols = [c for c in daily.columns if c.startswith("恢复")]
    print(f"每日汇总 {daily.shape[0]} 行 * {daily.shape[1]} 列  "
          f"在线和 {daily[on_cols].values.sum():.2f}(仅已闭合)  "
          f"故障和 {daily[f_cols].values.sum()}  "
          f"恢复和 {daily[r_cols].values.sum()}")
    return daily

# 未闭合会话明细块：只有下界，明确不进上方任何汇总
def build_unclosed_block(online: pd.DataFrame) -> List[list]:
    unc = online[online["未闭合"] == "是"].copy()
    if unc.empty:
        return []
    rows = [["未闭合会话（下界·不计入上方汇总）", "", ""],
            ["设备", "日期", "至少在线(小时)"]]
    for _, r in unc.sort_values(["日期", "device"]).iterrows():
        rows.append([r["device"], r["日期"].strftime("%Y-%m-%d"),
                     round(float(r["hours"]), 2)])
    rows.append(["合计", "", round(float(unc["hours"].sum()), 2)])
    return rows

# 总计块的数据：每台设备 + 总计行
def build_summary(daily: pd.DataFrame, boot: Dict[str, int],
                  devices: Sequence[str]) -> List[list]:
    rows = [["设备", "开机次数", "在线天数", "总在线时长(小时)", "日均在线(小时)"]]
    on_cols = [c for c in daily.columns if c.startswith("在线")]

    for dev in devices:
        col = next(c for c in daily.columns
                   if c.startswith("在线") and c.endswith(dev))
        total = daily[col].sum()
        rows.append([
            dev,
            boot.get(dev, 0),
            int((daily[col] > 0).sum()),                # 在线天数
            round(total, 2),
            round(total / len(daily), 2),               # 日均 = 总时长 / 天数
        ])

    grand = daily[on_cols].values.sum()
    rows.append(["总计",
                sum(r[1] for r in rows[1:]),
                len(daily),
                round(grand, 2),
                round(grand / len(daily), 2)])         # 全部设备合计 / 窗口天数
    return rows

# 六、写Excel
def style_sheet(ws, header_bold: bool = True) -> None:      # 表头加粗灰底居中、冻结窗格、按中文字宽自适应列宽
    if header_bold:
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9D9D9")
            cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"

    for col in ws.columns:
        letter = col[0].column_letter
        widest = 0
        for c in col:
            if c.value is None:
                continue
            # 逐字符数宽度：ASCII 算 1，中文算 2
            w = sum(2 if ord(ch) > 127 else 1 for ch in str(c.value))
            widest = max(widest, w)
        ws.column_dimensions[letter].width = min(widest + 3, 24)

# 三张sheet配置，格式按D4的列位置写（列号改变时：此处也要改）
def write_excel(detail: pd.DataFrame, daily: pd.DataFrame, code: pd.DataFrame,
                boot: Dict[str, int], devices: Sequence[str],
                xlsx: Path, unclosed_rows: Optional[List[list]] = None) -> None:
    xlsx.parent.mkdir(parents=True, exist_ok=True)

    with pd.ExcelWriter(xlsx, engine="openpyxl") as writer:
        detail.to_excel(writer, sheet_name="明细", index=False)
        daily.to_excel(writer, sheet_name="每日汇总", index=False)
        code.to_excel(writer, sheet_name="错误码统计", index=False)

        wb = writer.book

        # 明细：3 列时间 + 1 列小数
        ws = wb["明细"]
        for c in (3, 4, 7):                     # C 首条FAULT / D 末条FAULT / G 收尾时间
            for row in ws.iter_rows(min_row=2, min_col=c, max_col=c):
                row[0].number_format = "yyyy-mm-dd hh:mm:ss"
        for row in ws.iter_rows(min_row=2, min_col=9, max_col=9):   # I 时长(分钟)
            row[0].number_format = "0.0"

        # 每日汇总：日期 + 在线 3 列两位小数 + 计数 6 列整数
        ws = wb["每日汇总"]
        last = len(daily) + 1                   # 表头 1 行 + N 天，不写死 31
        for row in ws.iter_rows(min_row=2, max_row=last, min_col=1, max_col=1):
            row[0].number_format = "yyyy-mm-dd"
        for row in ws.iter_rows(min_row=2, max_row=last, min_col=2, max_col=4):
            row[0].number_format = "0.00"
        for row in ws.iter_rows(min_row=2, max_row=last, min_col=5, max_col=10):
            row[0].number_format = "0"          # 计数不能用 0.00

        # 总计块：空两行后从 A(last+3) 开始
        rows = build_summary(daily, boot, devices)
        start_row = last + 3
        for i, vals in enumerate(rows):
            r = start_row + i
            for j, v in enumerate(vals):
                cell = ws.cell(row=r, column=1 + j, value=v)
                if i == 0:                      # 块表头也灰底加粗
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill("solid", fgColor="D9D9D9")
                elif j == 3:                    # 总在线时长两位小数
                    cell.number_format = "0.00"
                            # 未闭合会话块：写在总计块下方，标下界、说明不进汇总
        if unclosed_rows:
            ur = start_row + len(rows) + 2
            for i, vals in enumerate(unclosed_rows):
                for j, v in enumerate(vals):
                    cell = ws.cell(row=ur + i, column=1 + j, value=v)
                    if i == 0:                  # 块标题：浅黄底加粗
                        cell.font = Font(bold=True)
                        cell.fill = PatternFill("solid", fgColor="FFF2CC")
                    elif i >= 2 and j == 2:     # 小时数两位小数
                        cell.number_format = "0.00"

        # 错误码统计：整表加筛选
        ws = wb["错误码统计"]
        ws.auto_filter.ref = ws.dimensions

        # 三张表统一格式
        for name in ("明细", "每日汇总", "错误码统计"):
            style_sheet(wb[name])

# 七、两张图（fig1/fig2）

# 每日故障次数折线图，三条线 = 三台设备
def fig1_daily_faults(daily: pd.DataFrame, devices: Sequence[str], out: Path) -> None:
    fig, ax = plt.subplots(figsize=(12, 5))

    for dev in devices:
        # 用找列不硬拼，避免分隔符不同撞 KeyError
        col = next(c for c in daily.columns
                   if c.startswith("故障") and c.endswith(dev))
        ax.plot(daily["日期"], daily[col], marker="o", markersize=4, label=dev)

    ax.set_xlabel("日期")
    ax.set_ylabel("故障次数")
    # 标题带口径：图被单独截图发出时，能说清 n 是怎么来的
    n = int(daily[[c for c in daily.columns if c.startswith("故障")]].values.sum())
    ax.set_title(f"每日故障次数(按FAULT行计,含连续重复上报,n={n})")
    ax.legend(title="设备", loc="upper right")
    ax.grid(alpha=0.3)
    ax.yaxis.set_major_locator(MultipleLocator(1))      # 故障次数没有 0.5

    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)                                      # 关掉，防止串到下一张图

# 错误码分布分组柱图：N 台设备 × M 个错误码，柱顶标次数
def fig2_code_dist(code: pd.DataFrame, devices: Sequence[str],
                   codes: Sequence[str], out: Path) -> pd.DataFrame:
    # 内存里先摆成矩阵，用 reindex 固定行列，缺的组合补 0，防止设备错位
    mat = (code.pivot_table(index="device", columns="错误码", values="ts",
                            aggfunc="count", fill_value=0)
           ).reindex(index=devices, columns=codes, fill_value=0)

    x = np.arange(len(devices))
    width = 0.15 * 5 / max(len(codes), 1)               # 5 个码时正好 0.15，和 D4 一致

    fig, ax = plt.subplots(figsize=(12, 6))
    for i, c in enumerate(codes):
        vals = mat[c].values
        bars = ax.bar(x + i * width, vals, width, label=c)
        # 柱顶标次数，0 不标；用 labels= 而不是 fmt，因为矩阵里是浮点
        ax.bar_label(bars, labels=[str(int(v)) if v > 0 else "" for v in vals],
                     fontsize=8, padding=2)

    ax.set_xticks(x + width * (len(codes) - 1) / 2)     # 刻度落在每组正中间
    ax.set_xticklabels(devices)
    ax.set_xlabel("设备")
    ax.set_ylabel("错误码出现次数")
    ax.set_title(f"错误码分布(n={int(mat.values.sum())}行)")
    ax.yaxis.set_major_locator(MultipleLocator(5))
    ax.legend(title="错误码")
    ax.grid(axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return mat

# 八、总验收
def check_all(detail: pd.DataFrame, daily: pd.DataFrame, code: pd.DataFrame,
              devices: Sequence[str], codes: Sequence[str]) -> bool:        # 10项对表，和D4基线比对
    f_cols = [c for c in daily.columns if c.startswith("故障")]
    on_cols = [c for c in daily.columns if c.startswith("在线")]
    piv = (code.pivot_table(index="device", columns="错误码", values="ts",
                            aggfunc="count", fill_value=0)
           ).reindex(index=devices, columns=codes, fill_value=0)

    checks = [
        ("明细行数", len(detail), BASELINE["明细行数"]),
        ("明细 FAULT条数 求和", detail["FAULT条数"].sum(), BASELINE["明细 FAULT条数 求和"]),
        ("明细 已修复", (detail["状态"] == "已修复").sum(), BASELINE["明细 已修复"]),
        ("明细 未修复", (detail["状态"] == "未修复").sum(), BASELINE["明细 未修复"]),
        ("每日汇总行数", len(daily), BASELINE["每日汇总行数"]),
        ("每日汇总 在线和", round(daily[on_cols].values.sum(), 2), BASELINE["每日汇总 在线和"]),
        ("每日汇总 故障和", daily[f_cols].values.sum(), BASELINE["每日汇总 故障和"]),
        ("错误码表行数", len(code), BASELINE["错误码表行数"]),
        ("图1 y值总和", daily[f_cols].values.sum(), BASELINE["图1 y值总和"]),
        ("图2 柱高总和", piv.values.sum(), BASELINE["图2 柱高总和"]),
    ]

    print("\n" + "-" * 58)
    ok_all = True
    for i, (name, got, want) in enumerate(checks, 1):
        ok = abs(float(got) - float(want)) < 0.01
        ok_all = ok_all and ok
        print(f"{i:>2}. {name:<18}{got:>9} 期望{want:<8}{'OK' if ok else '<-- 不符'}")
    print("-" * 58)
    return ok_all

# 九、命令行

# 统计窗口
def resolve_window(df: pd.DataFrame, start: Optional[str],
                   end: Optional[str]) -> Tuple[pd.Timestamp, pd.Timestamp]:
    boot = df.loc[df["event"] == "BOOT", "timestamp"].dropna()      # 用BOOT而不用全部记录，防止最后一台设备出现跨零点关机导致撑开原始数据
    base = boot if len(boot) else df["timestamp"].dropna()
    s = pd.Timestamp(start).normalize() if start else base.min().normalize()
    e = pd.Timestamp(end).normalize() if end else base.max().normalize()
    if e < s:
        raise SystemExit(f"--start {s.date()} 晚于 --end {e.date()}，窗口不成立")
    return s, e


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="analyze.py",
        description="设备日志一条命令出 Excel 台账 + 两张图(D5 合并版）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("示例：\n"
                "  python analyze.py --input device.log --output report.xlsx\n"
                "  python analyze.py -i device.log -o out/report.xlsx "
                "--start 2026-10-01 --end 2026-10-30\n"
                "  python analyze.py -i device.log -o report.xlsx --no-fig --strict\n"),
    )
    p.add_argument("-i", "--input", required=True, type=Path, help="输入日志文件")
    p.add_argument("-o", "--output", required=True, type=Path, help="输出 xlsx 路径")
    p.add_argument("--encoding", default="utf-8", help="日志编码，默认 utf-8")
    p.add_argument("--start", help="统计窗口起日 YYYY-MM-DD默认取日志首条")
    p.add_argument("--end", help="统计窗口止日 YYYY-MM-DD,默认取日志末条")
    p.add_argument("--devices", help="设备清单，逗号分隔；默认取日志里全部设备")
    p.add_argument("--codes", help="错误码清单，逗号分隔；默认按出现次数降序全取")
    p.add_argument("--no-fig", action="store_true", help="不画两张图")
    p.add_argument("--no-check", action="store_true", help="跳过 10 项基线核对")
    p.add_argument("--strict", action="store_true", help="基线不符时以退出码 4 结束")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    t0 = time.perf_counter()

    src: Path = args.input.expanduser()
    out: Path = args.output.expanduser()
    if not src.is_file():
        print(f"输入文件不存在：{src}", file=sys.stderr)
        return 2
    if out.suffix.lower() != ".xlsx":
        print(f"输出必须是 .xlsx:{out}", file=sys.stderr)
        return 2

    # ① 解析
    df = load_records(src, args.encoding)

    # ② 事件 / 错误码明细
    events = build_events(df)
    code = build_code_table(df)

    # ③ 在线时长
    online = build_online_detail(df)

    # ④ 每日汇总
    devices = ([d.strip() for d in args.devices.split(",") if d.strip()]
               if args.devices else sorted(df["device"].unique()))
    start, end = resolve_window(df, args.start, args.end)
    daily = build_daily(events, online, devices, start, end)
    print(f"统计窗口 {start.date()} ~ {end.date()}({len(daily)} 天）"
          f"  设备 {len(devices)} 台")

    # 窗口外的记录要提示，否则会被静默丢掉
    outside = int(((df["timestamp"] < start) |
                   (df["timestamp"] >= end + pd.Timedelta(days=1))).sum())
    if outside:
        print(f"注意：{outside} 条记录落在窗口外，用 --start/--end 调整")

    # ⑤ 指标
    metrics = compute_metrics(df)
    print_metrics(metrics, len(daily))

    # ⑥ 落盘
    boot = df[df["event"] == "BOOT"].groupby("device").size().to_dict()
    write_excel(events, daily, code, boot, devices, out,
                build_unclosed_block(online))

    codes = ([c.strip() for c in args.codes.split(",") if c.strip()]
             if args.codes else list(code["错误码"].value_counts().index))
    if not args.no_fig:
        fig1_daily_faults(daily, devices, out.parent / FIG1_NAME)
        if not code.empty:
            fig2_code_dist(code, devices, codes, out.parent / FIG2_NAME)

    # ⑦ 验收
    ok = True
    if not args.no_check:
        ok = check_all(events, daily, code, devices, codes)

    print(f"\n输出: {out}")
    if not args.no_fig:
        print(f"图片：{out.parent / FIG1_NAME}")
        if not code.empty:              # 没有错误码时不画第二张，也别报它
            print(f"      {out.parent / FIG2_NAME}")


    if args.strict and not ok:
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
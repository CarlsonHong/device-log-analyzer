from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")                                # 无头环境必须；且必须在 import pyplot 之前
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
from openpyxl.styles import Font,PatternFill,Alignment

# 常量区：用来定义后面代码要用的常量
DEVICES = ['AGV-017','AGV-018','AGV-021']
CODES = ['E4102','E3305','E2011','E1042','E5501']           # 根据次数降序排列
DATE_START , DATE_END = '2026-10-01','2026-10-30'

OUT = Path('output')
XLSX = OUT / 'report.xlsx'                                  # 生成report的excel表格
FIG1 = OUT / 'fig1_daily_faults.png'                        # 生成图1:每日故障次数折线图
FIG2 = OUT / 'fig2_code_distribution.png'                   # 生成图2:错误码分布柱状图

# 字体设置
plt.rcParams['font.sans-serif'] = ['SimHei','Noto Sans CJK SC',
                                   'WenQuanYi Zen Hei','Arial Unicode MS']
plt.rcParams['axes.unicode_minus'] = False

def load_records(path="records.csv"):
    df = pd.read_csv(path)
    df['timestamp'] = pd.to_datetime(df['timestamp'],format="%Y-%m-%d %H:%M:%S.%f")
    df = df.sort_values(['device','timestamp']).reset_index(drop=True)
    print('日志行数:',len(df), 'NaT数:',df['timestamp'].isna().sum(), '设备数量:',df['device'].nunique())
    print('组内有序:',df.groupby('device')['timestamp'].apply(lambda s: s.is_monotonic_increasing).all())
    return df

def make_event(dev , fault_row , closing_row):
    first = fault_row[0]['timestamp']                   # 盒子里第一条
    last  = fault_row[-1]['timestamp']                  # 盒子里最后一条

    if closing_row is None:
        event_name , event_time = None , None
    else:
        event_name = closing_row['event']
        event_time = closing_row['timestamp']

    return{
        '设备': dev,
        '首条FAULT': first,
        '末条FAULT': last,
        'FAULT条数': len(fault_row),
        '收尾事件': event_name,
        '收尾时间': event_time,
        '状态': '已修复' if event_name == 'RECOVER' else '未修复',
        '时长(分钟)': None if event_name is None
                        else round((event_time - first).total_seconds() / 60 , 1),
    }

def build_events(df):
    df = df.sort_values(['device','timestamp']).reset_index(drop=True)

    rows = []

    for dev , g in df.groupby('device'):                # 一台设备一组
        fault_row = []                                  # 一组新的空盒子

        for _ , r in g.iterrows():                      # _是行号，用不上，iterrows()把一张表变成一行一行吐，吐一次给两样东西，所以要用_和r来接收
            if r['event'] == 'FAULT':
                fault_row.append(r)                     # 是故障，先攒着
            elif fault_row:                             # 判断fault_row中是空还是非空，只有非空才能进入，然后打包成一个字典，最后再清空fault_row
                rows.append(make_event(dev , fault_row , r))
                fault_row = []                          # 换一个盒子


        if fault_row:                           # for循环扫完发现还有fault_row非空，说明是未修复的故障，然后append输出一个None收尾，进入make_event中的closing_row is None
            rows.append(make_event(dev , fault_row , None))         

    ev = pd.DataFrame(rows)
    ev = ev.sort_values(['设备','首条FAULT']).reset_index(drop=True)    # 按设备分块，块内按时间升序
    ev.insert(0 , '事件号' , range(1,len(ev) + 1))                      # 给每行提供一个可引用的编号

    print('事件数:',len(ev),'FAULT条数和:',ev['FAULT条数'].sum())
    print('状态:',ev['状态'].value_counts().to_dict())
    print('条数分布:',ev['FAULT条数'].value_counts().sort_index().to_dict())
    return ev

def build_code_table(df):
    # 只留三列：ts，device，code
    code = df[df['event'] == 'FAULT'][['timestamp','device','code']].copy()         # .copy()断开和df的关联
    code.columns = ['ts','device','错误码']                                          # 表头用的名字
    code = code.sort_values(['device','ts']).reset_index(drop=True)

    print('行数:',len(code),'错误码种类:',code['错误码'].nunique())
    print(code['错误码'].value_counts().to_dict())
    return code

def build_online_detail(df):
    df = df.sort_values(['device','timestamp']).reset_index(drop=True)
    rows = []

    def add_segment(start , end , dev , flag):
        d = start.normalize()                                   # 起点当天的00:00
        added = False
        while d <= end:                                         # <=算到最后一天
            day_end = d + pd.Timedelta(days=1)                  # 明天00:00
            seg_start = max(start,d)                            # 这天从哪开始
            seg_end = min(end,day_end)                          # 这天从哪结束
            hours = (seg_end - seg_start).total_seconds() / 3600
            if hours > 0:
                rows.append({'日期': d, 'device': dev,
                             'hours': hours, '未闭合': flag})
                added = True
            d = d + pd.Timedelta(days=1)
        if not added:                                           # 零长度对话留痕，防止丢失未闭合标记
            rows.append({'日期': start.normalize(), 'device': dev,
                         'hours': 0.0, '未闭合': flag})

    for dev , g in df.groupby('device'):
        boot_at = None                              # 上一次BOOT的时间
        prev_ts = None                              # 上一条记录的时间
        for _ , r in g.iterrows():
            if r['event'] == 'BOOT':
                if boot_at is not None:               # 上次没关机就重启了 -> 收一段未闭合
                    add_segment(boot_at, prev_ts, dev, '是')
                boot_at = r['timestamp']            # 开启新的一段
            elif r['event'] == 'SHUTDOWN':
                if boot_at is not None:             # 正常关机，收一段
                    add_segment(boot_at, r['timestamp'], dev, '否')
                    boot_at = None                  # 这一段结束
            prev_ts = r['timestamp']                # 每行都更新
        if boot_at is not None:                     # 日志结束了还没关机！！
            add_segment(boot_at, g['timestamp'].iloc[-1], dev, '是')

    on = pd.DataFrame(rows, columns=['日期','device','hours','未闭合'])
    print('在线明细行数:', len(on), '总时长:', round(on['hours'].sum(),2))
    print('未闭合段数:', (on['未闭合'] == '是').sum())
    return on

def build_daily(events,online):
    # 造骨架:30天*3台设备 = 90个格子
    days = pd.date_range(DATE_START, DATE_END, freq='D')            # 30个日期
    skel = pd.DataFrame(
        [(d , dev) for d in days for dev in DEVICES],               # 90种组合
        columns = ['日期','device'],
    )

    # 填在线时长
    on = online.groupby(['日期','device'], as_index=False)['hours'].sum()           # 同一天同一台可能有多段，sum合并成一行
    skel = skel.merge(on, on=['日期','device'], how='left')         # 左连接，连不上的留NaN
    skel['hours'] = skel['hours'].fillna(0.0)                      # NaN -> 0

    # 填故障数
    ev = events.rename(columns={'设备':'device'}).copy()            # events里的列名叫设备，skel/online用小写device
    ev = ev.dropna(subset=['收尾时间'])                 # 日志结束还没收尾的，先删除掉
    ev['日期'] = ev['收尾时间'].dt.normalize()          # 抹掉时分秒，只留00:00
    # 加的是FAULT条数（1/2/3），不是事件个数
    f = ev.groupby(['日期','device'], as_index=False)['FAULT条数'].sum()
    skel = skel.merge(f, on=['日期','device'], how='left')
    # 计数
    skel['FAULT条数'] = skel['FAULT条数'].fillna(0).astype(int)

    # 填恢复数
    r = (ev[ev['状态'] == '已修复'].groupby(['日期','device'], as_index=False).size()
    .rename(columns={'size':'恢复数'}))             # 数已修复的事件个数
    skel = skel.merge(r, on=['日期','device'], how='left')
    skel['恢复数'] = skel['恢复数'].fillna(0).astype(int)

    # 长表转宽表(重要)
    def wide(value,prefix):
        w = skel.pivot(index='日期',columns='device',values=value)
        # reindex把行和列固定住，缺的填0，不reindex，列会按设备号字母序排
        w = w.reindex(index=days, columns=DEVICES).fillna(0)
        w.columns = [f'{prefix}-{c}' for c in w.columns]              # 在线-AGV-017
        return w
    # 横向拼成9列
    daily = pd.concat([wide('hours','在线'),wide('FAULT条数','故障'),wide('恢复数','恢复')] ,axis=1)
    # concat后索引名会丢,reset_index出来会有一列叫index，补一次日期的名字
    daily.index.name = '日期'
    daily = daily.reset_index()

    print('每日汇总形状:',daily.shape,'NaN:',int(daily.isna().sum().sum()))
    print('在线和:',round(daily[[c for c in daily.columns if c.startswith('在线')]].values.sum(),2))
    print('故障和:',daily[[c for c in daily.columns if c.startswith('故障')]].values.sum())
    print('恢复和:',daily[[c for c in daily.columns if c.startswith('恢复')]].values.sum())
    return daily

# sheet的格式编辑
def style_sheet(ws,header_bold=True):
    if header_bold:
        # 第一行每个单元格：加厚、灰底、居中
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill('solid', fgColor='D9D9D9')      # 灰底
            cell.alignment = Alignment(horizontal='center', vertical='center')      # 居中
    ws.freeze_panes = 'A2'                  # 冻结窗格，滚动时表头不动

    # 列宽自适应：中文按2个字符宽算
    for col in ws.columns:
        letter = col[0].column_letter
        widest = 0
        for c in col:
            if c.value is None:
                continue
            # 逐字符数宽度：ASCII算1，中文算2            
            w = sum(2 if ord(ch) > 127 else 1 for ch in str(c.value))
            widest = max(widest, w)
        ws.column_dimensions[letter].width = min(widest + 3, 24)

# 计算总计块的数据
def build_summary(daily,boot):
    # 将第1行设为表头
    rows = [['设备','开机次数','在线天数','总在线时长(小时)','日均在线(小时)']]
    # 先把三个在线列名取出来
    on_cols = [c for c in daily.columns if c.startswith('在线')]
    for dev in DEVICES:
        col = next(c for c in daily.columns
                  if c.startswith('在线') and c.endswith(dev))
        total = daily[col].sum()                    # 这台设备30天总在线
        rows.append([
            dev,
            boot[dev],                              # 设备开机次数
            int((daily[col] > 0).sum()),            # 在线天数
            round(total,2),                         # 总在线时长
            round(total / len(daily), 2),           # 日均 = 总时长 / 30天
        ])
    # 总计行：在线天数写30
    grand = daily[on_cols].values.sum()

    rows.append(['总计',
                 sum(r[1] for r in rows[1:]),
                 len(daily),                            # 日历天数
                 round(grand, 2),
                 None])                                 # 留空，总计行的日均是三台合计，防止放在一列被误解
    return rows

# 写Excel(重要)
def write_excel(detail,daily,code,boot):
    OUT.mkdir(exist_ok=True)                        # output/ 不存在就建

    with pd.ExcelWriter(XLSX, engine='openpyxl') as writer:
        # 三个主体块，表头落在第一行
        detail.to_excel(writer, sheet_name='明细', index=False)
        daily.to_excel(writer, sheet_name='每日汇总', index=False)
        code.to_excel(writer, sheet_name='错误码统计', index=False)

        wb = writer.book
        # 明细：3列时间+1列小数
        ws = wb['明细']
        for c in (3, 4, 7):                 # C 首条FAULT/ D 末条FAULT/ G 收尾时间
            for row in ws.iter_rows(min_row=2, min_col=c, max_col=c):
                row[0].number_format = 'yyyy-mm-dd hh:mm:ss'
        for row in ws.iter_rows(min_row=2, min_col=9, max_col=9):             # I 时长（分钟）
            row[0].number_format = '0.0'

        # 每日汇总：日期+在线3列两位小数+计数6列整数
        ws = wb['每日汇总']
        for row in ws.iter_rows(min_row=2, max_row=31, min_col=1, max_col=1):
            row[0].number_format = 'yyyy-mm-dd'
        for row in ws.iter_rows(min_row=2, max_row=31, min_col=2, max_col=4):       # B~D 在线
            row[0].number_format = '0.00'
        for row in ws.iter_rows(min_row=2, max_row=31, min_col=5, max_col=10):      # E~J 计数
            row[0].number_format = '0'                      # 计数不能用0.00

        # 总计块：从A34开始，前面32、33空两行
        rows = build_summary(daily,boot)
        for i , vals in enumerate(rows):
            r = 34+i                            # 34表头，35~37三台设备
            for j , v in enumerate(vals):
                cell = ws.cell(row=r, column=1+j, value=v)
                if r == 34:                                 # 表头行也设为灰底
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill('solid',fgColor='D9D9D9')
                elif j == 3:                                # 总在线时长两位小数
                    cell.number_format = '0.00'

        # 错误码统计：整表+筛选
        ws = wb['错误码统计']
        ws.auto_filter.ref = ws.dimensions

        # 三个sheet统一格式
        for name in ('明细', '每日汇总', '错误码统计'):
            style_sheet(wb[name])

# 制作每日故障次数折线图，三条线 = 三台设备
def fig1_daily_faults(daily):
    fig, ax = plt.subplots(figsize=(12,5))

    for dev in DEVICES:
        # 用找列不硬拼，避免分隔符不同撞KeyError
        col = next(c for c in daily.columns
                   if c.startswith('故障') and c.endswith(dev))
        # marker = 'o'，让每个点都看得见，才能数出是30个点
        ax.plot(daily['日期'], daily[col], marker='o', markersize=4, label=dev)
    ax.set_xlabel('日期')
    ax.set_ylabel('故障次数')
    # 标题带口径：图被单独截图发出时，明确169条数据怎么来的
    ax.set_title('每日故障次数(按FAULT行计,含连续重复上报,n=169)')
    ax.legend(title='设备',loc='upper right')           # 设备名放右上角，避开数据
    ax.grid(alpha=0.3)                                 # 网格调淡，不遮挡线
    ax.yaxis.set_major_locator(MultipleLocator(1))     # 故障次数没有0.5

    fig.autofmt_xdate()             # 日期自动倾斜，防止重叠
    fig.tight_layout()
    fig.savefig(FIG1, dpi=150, bbox_inches='tight')
    plt.close(fig)                  # 关闭，防止第二张图携带第一张图的坐标轴

# 制作错误码分布柱状图：三台设备、五个错误码
def fig2_code_dist(code):
    # 内存中做3*5，用reindex，防止pivot的列按字母序，设备缺少某个错误码时不会少一整列，设备错位等问题
    mat = (code.pivot_table(index='device', columns='错误码', values='ts',
                            aggfunc='count', fill_value=0)).reindex(index=DEVICES,columns=CODES,fill_value=0)
    # 画图
    x = np.arange(len(DEVICES))                 # [0，1，2],三个组(设备)的位置
    width = 0.15                                # 5根柱(错误码)总宽0.75，组间要留白

    fig, ax = plt.subplots(figsize=(12,6))
    for i, c in enumerate(CODES):
        vals = mat[c].values
        bars = ax.bar(x + i * width, vals, width, label=c)
        # 柱顶标注次数，0不标，固用labels = 而不用 fmt='%d'，用int()转换，因为pivot出来的是浮点
        ax.bar_label(bars,labels=[str(int(v)) if v > 0 else "" for v in vals],
                     fontsize=8, padding=2)
    ax.set_xticks(x + width * 2)                            # 2 = (5-1)/2，刻度落在每组正中间
    ax.set_xticklabels(DEVICES)
    ax.set_xlabel('设备')
    ax.set_ylabel('错误码出现次数')
    ax.set_title('错误码分布(n=169行)')                       # 分母写进图里
    ax.yaxis.set_major_locator(MultipleLocator(5))          # 刻度固定间隔5
    ax.legend(title='错误码')
    ax.grid(axis='y', alpha=0.3)

    fig.tight_layout()
    fig.savefig(FIG2, dpi=150, bbox_inches='tight')
    plt.close(fig)
    return mat                                                  # 返回矩阵，check_all时用

# 总验收
def check_all(detail,daily,code):
    f_cols = [c for c in daily.columns if c.startswith('故障')]
    rec_cols = [c for c in daily.columns if c.startswith('恢复')]
    on_cols = [c for c in daily.columns if c.startswith('在线')]
    piv = (code.pivot_table(index='device', columns='错误码', values='ts',
                            aggfunc='count', fill_value=0)).reindex(index=DEVICES,columns=CODES,fill_value=0)
    checks =[
        ('明细行数', len(detail), 154),
        ('明细 FAULT条数 求和', detail['FAULT条数'].sum(), 169),
        ('明细 已修复', (detail['状态'] == '已修复').sum(), 148),
        ('明细 未修复', (detail['状态'] == '未修复').sum(), 6),
        ('每日汇总行数', len(daily), 30),
        ('每日汇总 在线和', round(daily[on_cols].values.sum(),2), 447.40),
        ('每日汇总 故障和', daily[f_cols].values.sum(), 169),
        ('错误码表行数', len(code), 169),
        ('图1 y值总和', daily[f_cols].values.sum(), 169),
        ('图2 柱高总和', piv.values.sum(), 169),
    ]             

    print('-' * 56) 
    for i, (name, got, want) in enumerate(checks,1):
        ok = 'OK' if abs(float(got) - float(want)) < 0.01 else '<-- 不符'  
        print(f'{i:>2}. {name:<18}{got:>9} 期望{want:<8}{ok}')
    print('-' * 56)

# 主函数
def main():
    OUT.mkdir(exist_ok=True)
    df = load_records()
    ev = build_events(df)
    code = build_code_table(df)
    on = build_online_detail(df)
    daily = build_daily(ev,on)

    boot = df[df['event'] == 'BOOT'].groupby('device').size().to_dict()             
    write_excel(ev,daily,code,boot)             # 先落Excel
    fig1_daily_faults(daily)                    # 再出图
    fig2_code_dist(code)
    check_all(ev, daily, code)                  # 最后统一检验


main()
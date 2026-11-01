import re
from pathlib import Path
import pandas as pd

# ① 把一行日志切成 5 段：时间、级别、设备、事件、剩下的
PAT = re.compile(r'^(\S+ \S+) \[(\w+)\] dev=(\S+) event=(\S+) ?(.*)$')
# ② 把“剩下的”再切成 key=value 对
KV  = re.compile(r'(\w+)=("[^"]*"|\S+)')

def parse_line(line):
    m = PAT.match(line)          # 拿这一行去匹配
    if not m:                    # 匹配不上
        return None              # 返回空，不要让它往下崩
    ts, level, dev, event, rest = m.groups()   # 5 段分别装进 5 个变量
    d = {'timestamp': ts, 'level': level, 'device': dev,
         'event': event, 'raw_extra': rest}     # 先装 4 个固定字段 + 原文
    for k, v in KV.findall(rest):   # 剩下的每个 key=value
        d[k] = v.strip('"')         # 去掉值两边的引号，塞进字典
    return d                        # 交出去

lines = Path('device.log').read_text(encoding='utf-8').splitlines()
rows = [r for r in (parse_line(l) for l in lines) if r]   # 每行都解析，丢掉 None
df = pd.DataFrame(rows)          # 变成表

print('日志行数', len(lines), '\n解析行数', len(rows), '\n未匹配', len(lines) - len(rows))
df.to_csv('records.csv', index=False, encoding='utf-8-sig')   # 存盘A

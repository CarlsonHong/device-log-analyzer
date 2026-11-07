import pandas as pd

df = pd.read_csv('records.csv')

# 将timestamp列转换为datetime类型
df['timestamp'] = pd.to_datetime(df['timestamp'], format='%Y-%m-%d %H:%M:%S.%f')

# 统计故障次数
n_faults = (df['event'] == 'FAULT').sum()

# 计算MTTR、悬挂时间和在线时间
mttr, hanging, uptime = [], [], []
uptime_detail = []                                  # 存储设备在线时间的详细信息
mttr_single = []                                    # 存储单次MTTR
unclosed = []                                       # 存储未闭合会话：当天BOOT没等到SHUTDOWN

for device,group in df.groupby('device'):           # 一台设备一台设备地看
    last_fault_time = None                          # 记住这次故障开始时间
    boot_at = None                                  # 记住这次开机时间
    fault_count = 0                                 # 本段连续故障内的 FAULT 行数（RECOVER/SHUTDOWN 时清零）

    for index,row in group.iterrows():                # 一条一条往下看
        e = row['event']

        if e == 'BOOT':
            if boot_at is not None:                                             # 上一次BOOT没等到SHUTDOWN
                unclosed.append({'设备':device, '开机时间':boot_at,
                                 '观测终点':prev_ts, '原因':'未关机又开机'})
            boot_at = row['timestamp']                # 记住开机时间

        elif e == 'FAULT':
            fault_count += 1                               # 故障次数+1
            if last_fault_time is None:                    # 只记首条故障，连续故障合并为一次
                last_fault_time = row['timestamp']         # 记住这次故障开始时间

        elif e == 'RECOVER':
            if last_fault_time is not None:                # 如果有故障
                mttr.append((row['timestamp'] - last_fault_time).total_seconds())  # 计算MTTR
                if fault_count == 1:                         # 如果只有一次故障的情况
                    mttr_single.append((row['timestamp'] - last_fault_time).total_seconds())  # 计算单次MTTR
                last_fault_time = None                       # 清空故障开始时间
                fault_count = 0                              # 清空故障次数

        elif e == 'SHUTDOWN':
            if last_fault_time is not None:
                hanging.append((row['timestamp'] - last_fault_time).total_seconds()) # 计算悬挂时间
                last_fault_time = None                       # 清空故障开始时间
                fault_count = 0                              # 清空故障次数
            if boot_at is not None:
                uptime.append((row['timestamp'] - boot_at).total_seconds())     # 计算在线时间
                uptime_detail.append({'device':device,'date':row['timestamp'].date(),'hour':(row['timestamp'] - boot_at).total_seconds()/3600})
                boot_at = None  
        prev_ts = row['timestamp']
    if boot_at is not None:
        unclosed.append({'设备': device, '开机时间': boot_at,
                        '观测终点': group['timestamp'].iloc[-1], '原因':'日志结束'})                             # 这台设备开机之后一直没关机，日志到头了——那这段开机时长没有终点，不能算。

######################### 统计输出结果 #########################

print('故障次数:', n_faults,'\n')

print('TOP5错误码:',(df['event'] == 'FAULT').groupby(df['code']).size().sort_values(ascending=False).head(5).rename('出现次数').rename_axis('错误码').reset_index,'\n')

print('MTTR:',len(mttr),'\n(单位:分钟)\n均值:',round(sum(mttr)/len(mttr)/60,1),'\n中位:',round(pd.Series(mttr).median()/60,1))
print('P90:',round(pd.Series(mttr).quantile(0.9)/60,1),'\nmax:',round(max(mttr)/60,1),'\n')

s = pd.Series(mttr_single)
print('单次故障MTTR:',len(mttr_single),'\n(单位:分钟)\n均值:',round(s.mean()/60,1),'\n中位:',round(s.median()/60,1),'\n')

h = pd.Series(hanging) / 60
print(pd.DataFrame([{
    '指标': '未修复故障挂起时长', '挂起数': len(h),
    '均值': round(h.mean(), 1), '中位': round(h.median(), 1),
    '最大': round(h.max(), 1), '口径': '下界·不计入 MTTR',
}]).to_string(index=False),'\n')

# 统计每台设备的在线时间
boots = df[df['event'] == 'BOOT'].groupby('device').size()                      # 统计设备开机次数
up = pd.DataFrame(uptime_detail)                                                # 将在线时间详细信息转换为DataFrame
days = up['date'].nunique() 

table = pd.DataFrame({
    '开机次数': boots, 
    '在线天数': up.groupby('device')['date'].nunique(),                                                          
    '总在线时长(小时)': up.groupby('device')['hour'].sum().round(2),
    '日均在线(小时)': up.groupby('device')['hour'].mean().round(2),
})                                                
table.index.name = '设备'                                                        # 把索引改为设备

# 增加总计行
table.loc['总计'] = {
    '开机次数':boots.sum(),
    '在线天数':up['date'].nunique(),
    '总在线时长(小时)':round(up['hour'].sum(),2),
    '日均在线(小时)':round(up['hour'].sum() / days,2)
}  

table['开机次数'] = table['开机次数'].round(0).astype(int)
table['在线天数'] = table['在线天数'].round(0).astype(int)

print(table.to_string())
print()
print(f'注：总计行的「在线天数」= 去重日历天数 {days} 天，非上方三行相加（三台同日在线只计 1 天）。')
print()
# 未闭合会话
print(f'未闭合会话: {len(unclosed)}段(未计入总在线时长)')
if unclosed:
    print(pd.DataFrame(unclosed).to_string(index=False))
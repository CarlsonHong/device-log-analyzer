# 项目：设备日志分析脚本
目标：输入一份设备日志，一条命令输出可算账的 Excel 台账

当前进度：D1（已完成） / 共 D7
上次做到：跑通 gen_log.py，生成 587 行 device.log；仓库已建，3 个文件已上传
现在卡在哪：无
已排除的方案：无
下一步：写 parse.py，把每行拆成 6 个固定字段（timestamp / level / device / event / code / msg），其余 key=value 先整段存进 extra 列；输出 records.csv，行数须等于 587
关键决策：数据为模拟生成（README 须注明）；RECOVER 行的 duration 与时间差不等，D3 要选一个


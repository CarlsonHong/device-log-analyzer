## extra 字段处理
我选：展开成列（丢弃 / 展开成列 / 整段保留）
理由：其余的键值对有net=wifi rssi、by=auto duration、reason=schedule；直接丢弃会导致日志数据不完整，整段保留穿插在数据中太复杂，我觉得展开成列反而会让日志可读性更高。
D3 算 MTTR 要用 duration，我的方案里怎么拿到它：日志中的extra字段处理后，duration的数据都是放在extra列中的。
我最不确定的一点：我选择处理extra字段的方法我不确定，因为我不知道D3算MTTR的时候会因此受到什么影响。

import random
from datetime import datetime, timedelta

random.seed(42)
DEVICES = ["AGV-017", "AGV-018", "AGV-021"]
CODES = ["E1042", "E2011", "E3305", "E4102", "E5501"]
start = datetime(2026, 10, 1, 8, 0, 0)

def ts(t, lvl, dev, ev, extra=""):
    return f'{t:%Y-%m-%d %H:%M:%S}.{random.randint(0,999):03d} [{lvl}] dev={dev} event={ev} {extra}\n'

with open("device.log", "w", encoding="utf-8") as f:
    for day in range(30):
        for dev in DEVICES:
            t = start + timedelta(days=day, minutes=random.randint(0, 20))
            f.write(ts(t, "INFO", dev, "BOOT", 'msg="system start, fw=1.2.3"'))
            t += timedelta(seconds=random.randint(2, 8))
            f.write(ts(t, "INFO", dev, "ONLINE", f"net=wifi rssi={random.randint(-70,-40)}"))
            for _ in range(random.randint(0, 4)):          # 每天 0–4 次故障
                t += timedelta(minutes=random.randint(20, 180))
                f.write(ts(t, "ERROR", dev, "FAULT", f'code={random.choice(CODES)} msg="fault detected"'))
                if random.random() < 0.85:                  # 15% 不恢复 → 制造缺失数据
                    t += timedelta(seconds=random.randint(30, 1800))
                    f.write(ts(t, "INFO", dev, "RECOVER", f"by=auto duration={random.randint(30,1800)}"))
            t += timedelta(minutes=random.randint(30, 120))
            f.write(ts(t, "INFO", dev, "SHUTDOWN", "reason=schedule"))
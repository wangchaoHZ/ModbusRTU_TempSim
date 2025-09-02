import tkinter as tk
from tkinter import ttk, messagebox
import serial
import struct
import threading
import time

# ==========================
# 配置（简约版）
# ==========================
REGISTER_COUNT = 8
TEMP_NAMES = [
    "正极电解液温度",
    "负极电解液温度",
    "负极储罐1温度",
    "负极储罐2温度",
    "泵空间温度",
    "功率箱温度",
    "备用1",
    "备用2",
]
TEMP_UNITS = "℃"
TEMP_MIN = -50.0
TEMP_MAX = 150.0
DEFAULT_TEMP = 22.4

# 简约浅深通用配色（偏中性）
BG = "#0D1117"           # 背景
PANEL_BG = BG            # 面板与背景一致，突出“横线分割”
TEXT = "#E6EDF7"
SUBTEXT = "#9BA1A6"
ACCENT = "#2F81F7"
SEP = "#30363D"
ENTRY_BG = "#161B22"
ENTRY_FG = TEXT
SUCCESS = "#22E58D"
DIM = "#4B5563"

# ==========================
# Modbus 逻辑
# ==========================
class ModbusSlave:
    def __init__(self, slave_id, temps):
        self.slave_id = slave_id
        self.temps = temps[:]
        self.registers = [self.temp_to_reg(t) for t in temps]

    @staticmethod
    def temp_to_reg(temp):
        val = int(round(float(temp) * 10))
        return max(0, min(65535, val))

    @staticmethod
    def reg_to_temp(reg):
        return reg / 10.0

    def set_temp(self, idx, temp):
        clamped = max(TEMP_MIN, min(TEMP_MAX, float(temp)))
        self.temps[idx] = clamped
        self.registers[idx] = self.temp_to_reg(clamped)

def calc_crc(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc

def build_read_response(slave, function, start, count):
    regs = slave.registers
    byte_count = count * 2
    values = b"".join(struct.pack(">H", regs[start + i]) for i in range(count))
    response = struct.pack("BBB", slave.slave_id, function, byte_count) + values
    crc = calc_crc(response)
    response += struct.pack("<H", crc)
    return response

def handle_request(request, slaves):
    if len(request) < 8:
        return None, None
    slave_id = request[0]
    function = request[1]
    idx = next((i for i, s in enumerate(slaves) if s.slave_id == slave_id), None)
    if idx is None:
        return None, None
    slave = slaves[idx]
    if function == 3:
        start = struct.unpack(">H", request[2:4])[0]
        count = struct.unpack(">H", request[4:6])[0]
        if start < 0 or start + count > len(slave.registers):
            return None, idx
        return build_read_response(slave, function, start, count), idx
    return None, idx

# ==========================
# 样式（简约、对齐、只用横线分割）
# ==========================
def set_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure("App.TFrame", background=BG)
    style.configure("Top.TFrame", background=BG)
    style.configure("Col.TFrame", background=PANEL_BG)

    style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 18, "bold"))
    style.configure("H1.TLabel", background=PANEL_BG, foreground=TEXT, font=("Segoe UI", 16, "bold"))
    style.configure("Group.TLabel", background=PANEL_BG, foreground=TEXT, font=("Segoe UI", 12, "bold"))
    style.configure("Field.TLabel", background=PANEL_BG, foreground=SUBTEXT, font=("Segoe UI", 12))
    style.configure("Unit.TLabel", background=PANEL_BG, foreground=SUBTEXT, font=("Segoe UI", 12))
    style.configure("Hint.TLabel", background=BG, foreground=SUBTEXT, font=("Segoe UI", 10))

    style.configure("TSeparator", background=SEP)

    style.configure("Primary.TButton",
                    font=("Segoe UI", 11, "bold"),
                    padding=(16, 8),
                    foreground=TEXT,
                    background=ACCENT)
    style.map("Primary.TButton",
              background=[("active", "#1F6FEB"), ("disabled", "#22314C")],
              foreground=[("disabled", "#8B939B")])

    style.configure("TButton",
        font=("Segoe UI", 11, "bold"),
        padding=(16, 8))

    style.configure("TEntry",
        fieldbackground=ENTRY_BG,
        background=ENTRY_BG,
        foreground=ENTRY_FG,
        insertcolor=ENTRY_FG,
        bordercolor=SEP,
        lightcolor=SEP,
        darkcolor=SEP,
        padding=(6, 4))

# ==========================
# 更醒目的通讯指示灯（大号 + 外环），仅在收到请求时闪一下
# ==========================
class DotIndicator(tk.Canvas):
    def __init__(self, master, size=18, bg=PANEL_BG):
        # 更大尺寸，更醒目
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0, bg=bg)
        self.size = size
        self.bg = bg
        self.default_fill = DIM
        self._after_id = None
        self._draw(self.default_fill)

    def _draw(self, fill_color):
        self.delete("all")
        s = self.size
        # 外环
        self.create_oval(1, 1, s-1, s-1, outline=ACCENT, width=2)
        # 内圆
        pad = 4
        self.create_oval(pad, pad, s-pad, s-pad, fill=fill_color, outline=fill_color)

    def pulse(self, ms=160):
        # 每次请求触发一次脉冲：点亮 ms 毫秒后恢复，不自动循环
        if self._after_id:
            self.after_cancel(self._after_id)
            self._after_id = None
        self._draw(SUCCESS)
        self._after_id = self.after(ms, lambda: self._draw(self.default_fill))

    # 兼容旧调用名
    def flash(self, ms=160):
        self.pulse(ms)

# ==========================
# 主应用（简约、居中、对齐）
# ==========================
class ModbusApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("温度传感器模拟")
        self.geometry("1200x780")
        self.minsize(1100, 600)

        set_style(self)
        self.configure(bg=BG)

        self.slaves = [
            ModbusSlave(1, [DEFAULT_TEMP] * REGISTER_COUNT),
            ModbusSlave(2, [DEFAULT_TEMP] * REGISTER_COUNT),
        ]
        self.serial_port = tk.StringVar(value="COM3")
        self.baudrate = tk.IntVar(value=9600)
        self.running = False

        # 顶部与主体（用 pack 让大容器居中；容器内部统一用 grid 对齐）
        self._build_top()
        self._build_body()

        self.thread = None

    # 顶部：标题 + 启停 + 串口（顶栏宽度限制并居中）
    def _build_top(self):
        top_wrap = ttk.Frame(self, style="Top.TFrame")
        top_wrap.pack(fill="x", padx=0, pady=(18, 8))

        top = ttk.Frame(top_wrap, style="Top.TFrame", padding=(20, 0))
        top.pack(anchor="n")  # 居中
        # 限宽容器（看起来更“中轴对齐”）
        top.grid_columnconfigure(0, weight=1)
        top.grid_columnconfigure(5, weight=0)

        ttk.Label(top, text="温度传感器模拟", style="Title.TLabel")\
            .grid(row=0, column=0, sticky="w", padx=(4, 24))

        self.btn_start = ttk.Button(top, text="启动设备", style="Primary.TButton", command=self.on_start)
        self.btn_start.grid(row=0, column=1, padx=(0, 8))
        self.btn_stop = ttk.Button(top, text="停止设备", command=self.on_stop, state="disabled")
        self.btn_stop.grid(row=0, column=2, padx=(0, 24))

        ttk.Label(top, text="串口：", style="Field.TLabel").grid(row=0, column=3, padx=(0, 6))
        ttk.Entry(top, textvariable=self.serial_port, width=10, justify="center").grid(row=0, column=4, padx=(0, 12))
        ttk.Label(top, text="波特率：", style="Field.TLabel").grid(row=0, column=5, padx=(0, 6))
        ttk.Entry(top, textvariable=self.baudrate, width=10, justify="center").grid(row=0, column=6, padx=(0, 0))

        # 顶部下方一条横线
        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=20, pady=(8, 4))

    # 主体：两个对称列，全部靠“横线分割”，严格三列对齐（标签/输入/单位）
    def _build_body(self):
        body_wrap = ttk.Frame(self, style="App.TFrame")
        body_wrap.pack(fill="both", expand=True, padx=0, pady=(4, 16))

        # 居中容器
        body = ttk.Frame(body_wrap, style="App.TFrame", padding=(20, 0))
        body.pack(anchor="n")  # 居中
        body.columnconfigure(0, weight=1, uniform="col")
        body.columnconfigure(1, weight=1, uniform="col")

        self.indicators = []

        # 左右两列
        self._build_column(body, index=0, grid_col=0, pad_right=18)
        self._build_column(body, index=1, grid_col=1, pad_right=0)

    def _build_column(self, parent, index: int, grid_col: int, pad_right=0):
        col = ttk.Frame(parent, style="Col.TFrame")
        col.grid(row=0, column=grid_col, sticky="n", padx=(0, pad_right))

        # 列宽限制 + 三列对齐：0=标签(右对齐), 1=输入(定宽), 2=单位或拉伸
        col.columnconfigure(0, weight=0, minsize=220)
        col.columnconfigure(1, weight=0, minsize=140)
        col.columnconfigure(2, weight=1)

        # 标题行
        ttk.Label(col, text=f"子系统 {index+1}", style="H1.TLabel").grid(row=0, column=0, sticky="w", pady=(2, 4))
        ind = DotIndicator(col, size=18, bg=PANEL_BG)   # 放大指示灯
        ind.grid(row=0, column=2, sticky="e")
        self.indicators.append(ind)

        ttk.Separator(col).grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 10))

        # 小节：温度参数
        ttk.Label(col, text="温度参数", style="Group.TLabel").grid(row=2, column=0, sticky="w", pady=(0, 4))
        ttk.Separator(col).grid(row=3, column=0, columnspan=3, sticky="ew", pady=(2, 8))

        # 温度行
        row = 4
        for i in range(REGISTER_COUNT):
            ttk.Label(col, text=f"{TEMP_NAMES[i]}：", style="Field.TLabel", anchor="e")\
                .grid(row=row, column=0, sticky="e", pady=6, padx=(0, 12))
            v = tk.DoubleVar(value=self.slaves[index].temps[i])
            e = ttk.Entry(col, textvariable=v, width=14, justify="center")
            e.grid(row=row, column=1, sticky="w", pady=4, padx=(0, 10))
            ttk.Label(col, text=TEMP_UNITS, style="Unit.TLabel").grid(row=row, column=2, sticky="w", pady=4)
            v.trace_add("write", lambda *_, si=index, ti=i, var=v: self.on_temp_change(si, ti, var))
            row += 1

        ttk.Separator(col).grid(row=row, column=0, columnspan=3, sticky="ew", pady=(8, 8))
        row += 1

        # 小节：系统信息
        ttk.Label(col, text="系统信息", style="Group.TLabel").grid(row=row, column=0, sticky="w", pady=(0, 4))
        row += 1
        ttk.Separator(col).grid(row=row, column=0, columnspan=3, sticky="ew", pady=(2, 8))
        row += 1

        ttk.Label(col, text="从站ID：", style="Field.TLabel", anchor="e").grid(row=row, column=0, sticky="e", pady=6, padx=(0, 12))
        sid = tk.IntVar(value=self.slaves[index].slave_id)
        ttk.Entry(col, textvariable=sid, width=12, justify="center").grid(row=row, column=1, sticky="w", pady=4, padx=(0, 10))
        sid.trace_add("write", lambda *_, idx=index, var=sid: self.on_slaveid_change(idx, var))

    # ========= 事件 =========
    def on_slaveid_change(self, idx, var):
        try:
            v = int(var.get())
            self.slaves[idx].slave_id = v
        except Exception:
            pass

    def on_temp_change(self, slave_idx, temp_idx, var):
        try:
            v = float(var.get())
            if TEMP_MIN <= v <= TEMP_MAX:
                self.slaves[slave_idx].set_temp(temp_idx, v)
        except Exception:
            pass

    # ========= 启停 =========
    def on_start(self):
        try:
            self.ser = serial.Serial(
                self.serial_port.get(),
                baudrate=int(self.baudrate.get()),
                bytesize=8, parity="N", stopbits=1, timeout=0.05,
            )
        except Exception as e:
            messagebox.showerror("串口错误", f"无法打开串口：\n{e}")
            return

        self.running = True
        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.thread = threading.Thread(target=self._rtu_loop, daemon=True)
        self.thread.start()

    def on_stop(self):
        self.running = False
        try:
            if hasattr(self, "ser") and self.ser:
                self.ser.close()
        except Exception:
            pass
        self.btn_start.config(state="normal")
        self.btn_stop.config(state="disabled")

    def _rtu_loop(self):
        while self.running:
            try:
                if self.ser.in_waiting:
                    req = self.ser.read(self.ser.in_waiting)
                    resp, idx = handle_request(req, self.slaves)
                    if idx in (0, 1):
                        # 所有 UI 更新用主线程调度，单次脉冲；不在其他时间闪烁
                        self.after(0, lambda i=idx: self.indicators[i].pulse())
                    if resp:
                        self.ser.write(resp)
                time.sleep(0.01)
            except Exception as e:
                print(f"串口异常: {e}")
                self.running = False
                break

# ==========================
# 启动
# ==========================
if __name__ == "__main__":
    app = ModbusApp()
    app.mainloop()
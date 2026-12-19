"""G7 媒资导入压测工作台。

选择视频/图片规格、遍历次数和导入时机后无人值守运行；也可以无设备模拟。
复用工作台的设备、拍摄、设置和相册页面代码，不另建一套 APP 操作。
"""
import argparse
import json
import os
import queue
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _entry in (ROOT / 'vendor', ROOT, HERE):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import tkinter as tk
from tkinter import messagebox, ttk

from stress_env import prepend_tool_paths
from stress_plan import (POLICIES, POLICY_HINTS, POLICY_LABELS, build_plan,
                         describe_plan, plan_totals)
from stress_session import run_device, run_folder, run_simulated
from stress_specs import (DEFAULT_CHECKED_IMAGE, DEFAULT_CHECKED_VIDEO,
                          DEFAULT_IMAGE_SPECS, DEFAULT_VIDEO_SPECS,
                          IMAGE_VARIANTS, image_spec, video_spec)
from studio.devices import Adb

PANEL_BG = '#ffffff'
PAGE_BG = '#f4f7fb'
TEXT = '#1f2d3d'
MUTED = '#6b7c93'
ACCENT = '#2f6fed'


class ScrollFrame(tk.Frame):
    """可滚动的规格列表；选中项多时用滚轮查看。"""

    def __init__(self, master, height=250):
        super().__init__(master, bg=PANEL_BG)
        self.canvas = tk.Canvas(self, height=height, bg=PANEL_BG, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side='left', fill='both', expand=True)
        self.scrollbar.pack(side='right', fill='y')
        self.inner = tk.Frame(self.canvas, bg=PANEL_BG)
        self.window = self.canvas.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', self._sync_region)
        self.canvas.bind('<Configure>', lambda event: self.canvas.itemconfigure(
            self.window, width=event.width))
        self.canvas.bind('<Enter>', lambda _: self.canvas.bind_all('<MouseWheel>', self._wheel))
        self.canvas.bind('<Leave>', lambda _: self.canvas.unbind_all('<MouseWheel>'))

    def _sync_region(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), 'units')


def format_event(kind, detail):
    if kind == 'step':
        return f"[{detail['index']}/{detail['total']}] {detail['label']}"
    if kind == 'media':
        label = '图片' if detail['kind'] == 'image' else '视频'
        return (f"  生成{label} {detail['label']}，待导入 {detail['pending']}，"
                f"用时 {detail['seconds']} 秒")
    if kind == 'media_failed':
        label = '图片' if detail['kind'] == 'image' else '视频'
        return (f"  生成{label} {detail['label']} 失败：{detail['error']}"
                f"（已记录 Failed，继续后面的规格）")
    if kind == 'batch':
        verified = {True: '已核对媒资库', False: '仅核对卡片', None: '未校验'}[detail['verified']]
        return (f"  导入 {detail['size']} 个（图片 {detail['image']}、视频 {detail['video']}），"
                f"耗时 {detail['seconds']} 秒，{verified}")
    if kind == 'warning':
        return '  提示：' + detail['message']
    if kind == 'error':
        return '  失败：' + detail['message']
    if kind == 'info':
        return '  ' + detail['message']
    return f'{kind}: {detail}'


class StressApp(tk.Tk):
    def __init__(self, root=ROOT):
        super().__init__()
        self.root_dir = Path(root)
        prepend_tool_paths()
        self.title('G7 媒资导入压测')
        width = min(1240, self.winfo_screenwidth() - 80)
        height = min(1000, self.winfo_screenheight() - 60)
        self.geometry(f'{width}x{height}+30+20')
        self.minsize(min(980, width), min(700, height))
        self.configure(bg=PAGE_BG)
        self.queue = queue.Queue()
        self.stop_event = threading.Event()
        self.busy = False
        self.folder = None
        self.steps_total = 0
        self.video_specs = list(DEFAULT_VIDEO_SPECS)
        self.video_vars = {}
        self.image_vars = {}
        self.devices = {}
        self.device_states = {}

        # 不预置任何手机序列号或眼镜名称：手机来自当前电脑的 ADB 列表，
        # 眼镜名称由使用者在运行时按 APP 显示内容填写。
        self.phone_label = tk.StringVar()
        self.glasses_name = tk.StringVar()
        self.rounds = tk.StringVar(value='1')
        self.policy = tk.StringVar(value='per_round')
        self.verify = tk.BooleanVar(value=True)
        self.plan_info = tk.StringVar(value='')
        self.step_var = tk.StringVar(value='尚未开始')
        self.summary_var = tk.StringVar(value='选择规格、遍历次数和导入时机后开始')

        self._styles()
        self._build()
        self.rounds.trace_add('write', lambda *_: self.update_plan_info())
        self.policy.trace_add('write', lambda *_: (self._update_policy_hint(),
                                                    self.update_plan_info()))
        self.refresh_phones()
        self.update_plan_info()
        self._update_policy_hint()
        self.after(100, self.poll)
        self.protocol('WM_DELETE_WINDOW', self.close)

    def _styles(self):
        style = ttk.Style(self)
        style.configure('TButton', font=('Microsoft YaHei', 9))
        style.configure('TEntry', font=('Microsoft YaHei', 9))
        style.configure('TCombobox', font=('Microsoft YaHei', 9))
        style.configure('White.TLabel', background=PANEL_BG, foreground=TEXT)
        style.configure('Hint.TLabel', background=PANEL_BG, foreground=MUTED,
                        font=('Microsoft YaHei', 8))
        style.configure('White.TRadiobutton', background=PANEL_BG, foreground=TEXT,
                        font=('Microsoft YaHei', 9))

    def _panel(self, parent, title):
        outer = tk.Frame(parent, bg=PANEL_BG, highlightbackground='#dfe6ef',
                         highlightthickness=1)
        tk.Label(outer, text=title, bg=PANEL_BG, fg=TEXT,
                 font=('Microsoft YaHei', 10, 'bold')).pack(anchor='w', padx=12, pady=(9, 2))
        body = tk.Frame(outer, bg=PANEL_BG)
        body.pack(fill='both', expand=True, padx=12, pady=(2, 10))
        return outer, body

    def _build(self):
        header = tk.Frame(self, bg='#16324f')
        header.pack(fill='x')
        tk.Label(header, text='G7 媒资导入压测', bg='#16324f', fg='white',
                 font=('Microsoft YaHei', 16, 'bold')).pack(anchor='w', padx=20, pady=(12, 0))
        tk.Label(header, text='按规格生成媒资，按选定时机导入，记录每批耗时和媒资库增量',
                 bg='#16324f', fg='#9fb6cd',
                 font=('Microsoft YaHei', 9)).pack(anchor='w', padx=20, pady=(0, 12))
        self._build_device()
        # 日志、操作行和运行设置先占住底部，规格列表占用剩余高度；
        # 窗口变矮时滚动列表收缩，日志不会被挤出窗口。
        self._build_log()
        self._build_actions()
        self._build_options()
        self._build_specs()

    def _build_device(self):
        outer, body = self._panel(self, '设备')
        outer.pack(fill='x', padx=16, pady=(10, 8))
        tk.Label(body, text='手机', bg=PANEL_BG, fg=TEXT,
                 font=('Microsoft YaHei', 9)).grid(row=0, column=0, sticky='w', pady=2)
        self.phone_box = ttk.Combobox(body, textvariable=self.phone_label,
                                      state='readonly', width=36)
        self.phone_box.grid(row=0, column=1, sticky='w', padx=(8, 8), pady=2)
        ttk.Button(body, text='刷新设备', command=self.refresh_phones).grid(
            row=0, column=2, sticky='w', pady=2)
        tk.Label(body, text='眼镜蓝牙名称', bg=PANEL_BG, fg=TEXT,
                 font=('Microsoft YaHei', 9)).grid(row=1, column=0, sticky='w', pady=2)
        ttk.Entry(body, textvariable=self.glasses_name, width=34).grid(
            row=1, column=1, sticky='w', padx=(8, 8), pady=2)
        tk.Label(body, text='型号 G7', bg=PANEL_BG, fg=MUTED,
                 font=('Microsoft YaHei', 9)).grid(row=1, column=2, sticky='w', pady=2)
        ttk.Label(body, style='Hint.TLabel',
                  text='压测前需在 APP 中完成登录和配对，并保证没有待导入媒资；'
                       '眼镜名称按 APP 中显示的完整蓝牙名称填写。').grid(
            row=2, column=0, columnspan=3, sticky='w', pady=(4, 0))

    def _build_specs(self):
        container = tk.Frame(self, bg=PAGE_BG)
        container.pack(fill='both', expand=True, padx=16, pady=(0, 8))
        container.columnconfigure(0, weight=3)
        container.columnconfigure(1, weight=2)
        container.rowconfigure(0, weight=1)

        video_outer, video_body = self._panel(container, '视频规格（可多选）')
        video_outer.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
        tools = tk.Frame(video_body, bg=PANEL_BG)
        tools.pack(fill='x', pady=(0, 4))
        for text, command in (('全选', lambda: self._set_video_all(True)),
                              ('清空', lambda: self._set_video_all(False)),
                              ('添加自定义…', self.add_custom_video)):
            ttk.Button(tools, text=text, command=command).pack(side='left', padx=(0, 6))
        self.video_scroll = ScrollFrame(video_body, height=270)
        self.video_scroll.pack(fill='both', expand=True)
        self._render_video_specs()

        image_outer, image_body = self._panel(container, '图片规格')
        image_outer.grid(row=0, column=1, sticky='nsew')
        for orientation, label in IMAGE_VARIANTS:
            spec = image_spec(orientation)
            var = tk.BooleanVar(value=spec.label in DEFAULT_CHECKED_IMAGE)
            var.trace_add('write', lambda *_: self.update_plan_info())
            self.image_vars[orientation] = var
            tk.Checkbutton(image_body, text=label, variable=var,
                           bg=PANEL_BG, activebackground=PANEL_BG, anchor='w',
                           font=('Microsoft YaHei', 9),
                           command=self.update_plan_info).pack(anchor='w', pady=2)
        ttk.Label(image_body, style='Hint.TLabel', justify='left',
                  text='G7 拍摄设置只有 Photo Watermark，\n'
                       '没有图片分辨率或方向选项。\n'
                       '图片按默认规格生成，多张请用遍历次数。').pack(anchor='w', pady=(8, 0))

    def _build_options(self):
        outer, body = self._panel(self, '运行设置')
        outer.pack(side='bottom', fill='x', padx=16, pady=(0, 6))
        left = tk.Frame(body, bg=PANEL_BG)
        left.pack(side='left', fill='y', padx=(0, 24))
        tk.Label(left, text='遍历次数', bg=PANEL_BG, fg=TEXT,
                 font=('Microsoft YaHei', 9)).grid(row=0, column=0, sticky='w')
        ttk.Spinbox(left, from_=1, to=999, textvariable=self.rounds, width=6).grid(
            row=0, column=1, sticky='w', padx=(8, 0))
        tk.Label(left, text='每次遍历按上面列表顺序各生成一个媒资。', bg=PANEL_BG,
                 fg=MUTED, font=('Microsoft YaHei', 8)).grid(
            row=1, column=0, columnspan=2, sticky='w', pady=(2, 8))
        tk.Checkbutton(left, text='核对导入后的 APP 媒资库数量', variable=self.verify,
                       bg=PANEL_BG, activebackground=PANEL_BG, anchor='w',
                       font=('Microsoft YaHei', 9)).grid(
            row=2, column=0, columnspan=2, sticky='w')
        ttk.Label(left, style='Hint.TLabel', justify='left',
                  text='需要可读取 APP 数据库的调试安装包；\n'
                       '读取不到时只校验待导入卡片。').grid(
            row=3, column=0, columnspan=2, sticky='w')
        ttk.Label(left, style='White.TLabel', textvariable=self.plan_info,
                  font=('Microsoft YaHei', 9, 'bold')).grid(
            row=4, column=0, columnspan=2, sticky='w', pady=(10, 0))

        right = tk.Frame(body, bg=PANEL_BG)
        right.pack(side='left', fill='both', expand=True)
        tk.Label(right, text='导入时机', bg=PANEL_BG, fg=TEXT,
                 font=('Microsoft YaHei', 9)).pack(anchor='w')
        for policy in POLICIES:
            ttk.Radiobutton(right, text=POLICY_LABELS[policy], value=policy,
                            variable=self.policy, style='White.TRadiobutton').pack(
                anchor='w', pady=1)
        self.policy_hint = ttk.Label(right, style='Hint.TLabel', wraplength=560)
        self.policy_hint.pack(anchor='w', pady=(4, 0))

    def _build_actions(self):
        frame = tk.Frame(self, bg=PAGE_BG)
        frame.pack(side='bottom', fill='x', padx=16, pady=(0, 6))
        self.start_btn = tk.Button(
            frame, text='开始压测', command=self.start, bg=ACCENT, fg='white',
            activebackground='#2458c4', activeforeground='white', relief='flat',
            padx=20, pady=6, font=('Microsoft YaHei', 10, 'bold'))
        self.start_btn.pack(side='left')
        self.simulate_btn = tk.Button(
            frame, text='无设备模拟', command=self.simulate, bg='#e8eef7', fg=TEXT,
            activebackground='#d7e2f3', relief='flat', padx=14, pady=6,
            font=('Microsoft YaHei', 9))
        self.simulate_btn.pack(side='left', padx=(8, 0))
        self.stop_btn = tk.Button(
            frame, text='停止', command=self.stop, bg='#f2f2f2', fg='#9aa7b5',
            activebackground='#ecc4c4', relief='flat', padx=14, pady=6,
            disabledforeground='#9aa7b5', state='disabled',
            font=('Microsoft YaHei', 9))
        self.stop_btn.pack(side='left', padx=(8, 0))
        self.open_btn = tk.Button(
            frame, text='打开结果目录', command=self.open_folder, bg='#e8eef7', fg=TEXT,
            activebackground='#d7e2f3', relief='flat', padx=14, pady=6,
            state='disabled', font=('Microsoft YaHei', 9))
        self.open_btn.pack(side='left', padx=(8, 0))

        status = tk.Frame(frame, bg=PAGE_BG)
        status.pack(side='left', fill='x', expand=True, padx=(18, 0))
        self.progress = ttk.Progressbar(status, mode='determinate', maximum=1)
        self.progress.pack(fill='x')
        tk.Label(status, textvariable=self.step_var, bg=PAGE_BG, fg=MUTED,
                 font=('Microsoft YaHei', 8), anchor='w').pack(fill='x', pady=(2, 0))
        tk.Label(status, textvariable=self.summary_var, bg=PAGE_BG, fg=TEXT,
                 font=('Microsoft YaHei', 9), anchor='w').pack(fill='x')

    def _build_log(self):
        outer, body = self._panel(self, '运行日志')
        outer.pack(side='bottom', fill='x', padx=16, pady=(0, 12))
        self.log = tk.Text(body, height=7, bg='#0f1c2e', fg='#d8e2ee', relief='flat',
                           insertbackground='white', font=('Consolas', 9), wrap='word')
        scrollbar = ttk.Scrollbar(body, orient='vertical', command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set, state='disabled')
        self.log.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        self.log.tag_configure('info', foreground='#9fb3c8')
        self.log.tag_configure('ok', foreground='#5dd39e')
        self.log.tag_configure('warn', foreground='#ffc857')
        self.log.tag_configure('err', foreground='#ff7b72')
        self.log.tag_configure('title', foreground='#7fb3ff')

    def _render_video_specs(self):
        for child in self.video_scroll.inner.winfo_children():
            child.destroy()
        for index, spec in enumerate(self.video_specs):
            var = self.video_vars.get(spec.label)
            if var is None:
                var = tk.BooleanVar(value=spec.label in DEFAULT_CHECKED_VIDEO)
                var.trace_add('write', lambda *_: self.update_plan_info())
                self.video_vars[spec.label] = var
            check = tk.Checkbutton(
                self.video_scroll.inner, text=spec.label, variable=var, bg=PANEL_BG,
                activebackground=PANEL_BG, anchor='w', font=('Microsoft YaHei', 9),
                command=self.update_plan_info)
            check.grid(row=index // 2, column=index % 2, sticky='w', padx=(2, 18), pady=1)
            check.bind('<MouseWheel>', self.video_scroll._wheel)

    def _set_video_all(self, value):
        for var in self.video_vars.values():
            var.set(value)

    def add_custom_video(self):
        dialog = tk.Toplevel(self)
        dialog.title('添加自定义视频规格')
        dialog.configure(bg=PAGE_BG)
        dialog.transient(self)
        dialog.grab_set()
        fields = (('width', '宽度（像素）', '1920'), ('height', '高度（像素）', '1080'),
                  ('fps', '帧率', '30'), ('duration', '时长（秒）', '30'))
        values = {}
        for row, (key, label, default) in enumerate(fields):
            tk.Label(dialog, text=label, bg=PAGE_BG, fg=TEXT,
                     font=('Microsoft YaHei', 9)).grid(row=row, column=0, sticky='e',
                                                       padx=(14, 8), pady=4)
            values[key] = tk.StringVar(value=default)
            ttk.Entry(dialog, textvariable=values[key], width=12).grid(
                row=row, column=1, sticky='w', pady=4)

        def confirm():
            try:
                spec = video_spec(int(values['width'].get()), int(values['height'].get()),
                                  int(values['fps'].get()), int(values['duration'].get()))
            except ValueError as error:
                messagebox.showwarning('规格无效', str(error), parent=dialog)
                return
            if spec.label in self.video_vars:
                messagebox.showwarning('规格重复', '该规格已在列表中。', parent=dialog)
                return
            self.video_specs.append(spec)
            var = tk.BooleanVar(value=True)
            var.trace_add('write', lambda *_: self.update_plan_info())
            self.video_vars[spec.label] = var
            self._render_video_specs()
            self.update_plan_info()
            dialog.destroy()

        buttons = tk.Frame(dialog, bg=PAGE_BG)
        buttons.grid(row=len(fields), column=0, columnspan=2, pady=(8, 12))
        ttk.Button(buttons, text='确定', command=confirm).pack(side='left', padx=6)
        ttk.Button(buttons, text='取消', command=dialog.destroy).pack(side='left', padx=6)

    def refresh_phones(self):
        try:
            devices = Adb().devices()
        except Exception as error:
            self.devices = {}
            self.phone_box.configure(values=())
            self.write_log('warn', f'读取手机设备失败：{error}')
            return
        labels = []
        usable = []
        self.devices = {}
        self.device_states = {}
        for device in devices:
            label = f'{device.serial} · {device.model} · {device.state}'
            labels.append(label)
            self.devices[label] = device.serial
            self.device_states[label] = device.state
            if device.state == 'device':
                usable.append(label)
        self.phone_box.configure(values=tuple(labels))
        if self.phone_label.get() in self.devices:
            return
        # 只有一台可用手机时自动选中；多台或未授权/离线时保持空值。
        self.phone_label.set(usable[0] if len(usable) == 1 else '')
        if labels:
            self.write_log('info', f'发现 {len(labels)} 台 ADB 设备。')
        else:
            self.write_log('warn', '没有发现 ADB 设备，请连接手机并开启 USB 调试。')

    def selected_specs(self):
        videos = [spec for spec in self.video_specs if self.video_vars[spec.label].get()]
        images = [spec for spec in DEFAULT_IMAGE_SPECS
                  if self.image_vars[spec.orientation].get()]
        return videos + images

    def rounds_value(self):
        try:
            value = int(self.rounds.get())
        except ValueError:
            raise ValueError('遍历次数必须是整数。') from None
        if not 1 <= value <= 999:
            raise ValueError('遍历次数必须在 1 到 999 之间。')
        return value

    def update_plan_info(self):
        try:
            steps = build_plan(self.selected_specs(), self.rounds_value(), self.policy.get())
        except ValueError:
            self.plan_info.set('计划：请至少勾选一个规格，并填写 1 到 999 次。')
            return
        totals = plan_totals(steps)
        seconds = totals['video_seconds']
        duration = (f'，录像约 {seconds / 3600:.1f} 小时' if seconds >= 3600
                    else f'，录像约 {seconds / 60:.0f} 分钟')
        self.plan_info.set(f'计划：{totals["media"]} 个媒资，{totals["imports"]} 次导入，'
                           f'最大批次 {totals["largest_batch"]} 个{duration}')

    def _update_policy_hint(self):
        self.policy_hint.configure(text=POLICY_HINTS[self.policy.get()])

    def _collect(self, simulate):
        specs = self.selected_specs()
        rounds = self.rounds_value()
        policy = self.policy.get()
        steps = build_plan(specs, rounds, policy)
        phone = ''
        glasses = self.glasses_name.get().strip()
        if simulate:
            glasses = glasses or '未连接设备（模拟）'
        else:
            phone = self.devices.get(self.phone_label.get(), '')
            if not phone:
                raise ValueError('请选择手机设备；没有设备时可先点“无设备模拟”。')
            if self.device_states.get(self.phone_label.get()) != 'device':
                raise ValueError('所选手机未授权或离线，请点“刷新设备”后选择状态正常的手机。')
            if not glasses:
                raise ValueError('请填写 G7 眼镜蓝牙完整名称，例如 DPVR G7_XXXX。')
            from studio.config import resolve_device
            resolve_device(self.root_dir, 'G7', 'G7', glasses)
        meta = {'mode': 'simulate' if simulate else 'device', 'model': 'G7',
                'phone': phone, 'glasses_name': glasses, 'policy': policy,
                'policy_label': POLICY_LABELS[policy], 'rounds': rounds,
                'specs': [spec.to_dict() for spec in specs],
                'plan': plan_totals(steps), 'verify_counts': bool(self.verify.get())}
        return steps, meta

    def start(self):
        if self.busy:
            return
        try:
            steps, meta = self._collect(simulate=False)
        except ValueError as error:
            messagebox.showwarning('无法开始', str(error))
            return
        plan = meta['plan']
        if plan['media'] > 200 or plan['video_seconds'] > 7200:
            hours = plan['video_seconds'] / 3600
            if not messagebox.askyesno(
                    '确认压测规模',
                    f"计划生成 {plan['media']} 个媒资，仅录像约 {hours:.1f} 小时。\n"
                    '这会运行很久，确定继续吗？'):
                return
        self._begin(steps, meta)

    def simulate(self):
        if self.busy:
            return
        try:
            steps, meta = self._collect(simulate=True)
        except ValueError as error:
            messagebox.showwarning('无法模拟', str(error))
            return
        self._begin(steps, meta)

    def _begin(self, steps, meta):
        try:
            folder = run_folder(self.root_dir)
        except OSError as error:
            messagebox.showerror('无法创建结果目录', str(error))
            return
        self.busy = True
        self.stop_event.clear()
        self.steps_total = len(steps)
        self.folder = folder
        self.progress.configure(maximum=max(1, self.steps_total), value=0)
        self.step_var.set(f'0/{self.steps_total} 步')
        self.summary_var.set('运行中…')
        self.start_btn.configure(state='disabled')
        self.simulate_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal', bg='#f3d9d9', fg='#8a2f2f')
        self.open_btn.configure(state='disabled')
        mode = '无设备模拟' if meta['mode'] == 'simulate' else '真机压测'
        self.write_log('title', f'开始{mode}：{describe_plan(steps)}')
        self.write_log('info', f'导入时机：{meta["policy_label"]}；结果目录：{self.folder}')
        threading.Thread(target=self._worker, args=(steps, meta, self.folder),
                         daemon=True).start()

    def _worker(self, steps, meta, folder):
        emit = lambda kind, detail: self.queue.put(('event', kind, detail))
        try:
            if meta['mode'] == 'device':
                outcome = run_device(self.root_dir, meta['phone'], meta['glasses_name'],
                                     steps, meta, folder, emit=emit,
                                     stop=self.stop_event,
                                     verify_counts=meta['verify_counts'])
            else:
                outcome = run_simulated(steps, meta, folder, emit=emit, stop=self.stop_event)
            self.queue.put(('done', outcome, folder))
        except Exception as error:
            self.queue.put(('fatal', error))

    def poll(self):
        try:
            while True:
                item = self.queue.get_nowait()
                if item[0] == 'event':
                    self._show_event(item[1], item[2])
                elif item[0] == 'done':
                    self._finish(item[1], item[2])
                elif item[0] == 'fatal':
                    self._fatal(item[1])
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def _show_event(self, kind, detail):
        if kind == 'step':
            self.progress.configure(value=detail['index'])
            self.step_var.set(f'{detail["index"]}/{detail["total"]} 步')
        levels = {'media': 'ok', 'media_failed': 'err', 'batch': 'ok',
                  'warning': 'warn', 'error': 'err', 'info': 'info', 'step': 'info'}
        self.write_log(levels.get(kind, 'info'), format_event(kind, detail))

    def _finish(self, outcome, folder):
        self.busy = False
        self.start_btn.configure(state='normal')
        self.simulate_btn.configure(state='normal')
        self.stop_btn.configure(state='disabled', bg='#f2f2f2', fg='#9aa7b5')
        self.open_btn.configure(state='normal')
        self.folder = Path(folder)
        labels = {'COMPLETED': '压测完成', 'PARTIAL': '压测完成（有失败）',
                  'FAILED': '压测失败', 'INTERRUPTED': '已停止'}
        totals = outcome.totals or {}
        self.summary_var.set(
            f'{labels[outcome.status]}：生成成功 {totals.get("media_generated", 0)} 个，'
            f'失败 {totals.get("media_failed", 0)} 个，'
            f'导入 {totals.get("media_imported", 0)} 个，{totals.get("batches", 0)} 次导入，'
            f'用时 {outcome.seconds:.1f} 秒')
        self.write_log('title', self.summary_var.get())
        self.write_log('title', f'报告：{self.folder / "report.html"}')
        self.write_log('title', f'Excel：{self.folder / "report.xlsx"}')
        if outcome.status == 'FAILED':
            message = (outcome.failure or {}).get('message', '未知错误')
            messagebox.showerror('压测失败', f'{message}\n\n报告目录：{self.folder}')
        elif outcome.status == 'PARTIAL':
            messagebox.showwarning(
                '压测完成，有失败项',
                f'有 {totals.get("media_failed", 0)} 条媒资记录为 Failed，已继续执行后面的规格。'
                f'\n\n明细：{self.folder / "report.xlsx"}')
        elif outcome.status == 'INTERRUPTED':
            self.write_log('warn', '已按请求停止，未执行的步骤没有记录。')

    def _fatal(self, error):
        self.busy = False
        self.start_btn.configure(state='normal')
        self.simulate_btn.configure(state='normal')
        self.stop_btn.configure(state='disabled', bg='#f2f2f2', fg='#9aa7b5')
        self.summary_var.set('运行异常：' + str(error))
        self.write_log('err', '运行异常：' + str(error))
        messagebox.showerror('运行异常', str(error))

    def stop(self):
        if self.busy:
            self.stop_event.set()
            self.write_log('warn', '已请求停止：当前步骤结束后退出。')

    def open_folder(self):
        if self.folder and Path(self.folder).exists():
            os.startfile(self.folder)

    def write_log(self, level, message):
        self.log.configure(state='normal')
        self.log.insert('end', f'{datetime.now():%H:%M:%S}  {message}\n', level)
        self.log.see('end')
        self.log.configure(state='disabled')

    def close(self):
        if self.busy:
            if not messagebox.askyesno('正在压测', '压测仍在进行，停止并关闭窗口？'):
                return
            self.stop_event.set()
        self.destroy()


def parse_specs(args):
    if args.all_specs:
        return list(DEFAULT_VIDEO_SPECS) + list(DEFAULT_IMAGE_SPECS)
    if not args.specs:
        return ([spec for spec in DEFAULT_VIDEO_SPECS
                 if spec.label in DEFAULT_CHECKED_VIDEO]
                + [spec for spec in DEFAULT_IMAGE_SPECS
                   if spec.label in DEFAULT_CHECKED_IMAGE])
    specs = []
    for token in args.specs.split(','):
        token = token.strip()
        match = re.fullmatch(r'(\d+)x(\d+)@(\d+)fps:(\d+)s', token)
        if match:
            specs.append(video_spec(*(int(group) for group in match.groups())))
            continue
        if token == 'image:Default':
            specs.append(image_spec('Default'))
            continue
        raise ValueError(f'无法识别规格：{token}；视频写作 1920x1080@60fps:30s，'
                         '图片写作 image:Default。')
    return specs


def cli(argv=None):
    parser = argparse.ArgumentParser(description='G7 媒资导入压测（无设备模拟或真机运行）')
    parser.add_argument('--simulate', action='store_true', help='无设备模拟运行')
    parser.add_argument('--phone', help='真机运行时的手机序列号')
    parser.add_argument('--glasses', help='真机运行时的 G7 眼镜蓝牙完整名称')
    parser.add_argument('--rounds', type=int, default=1, help='遍历次数，默认 1')
    parser.add_argument('--policy', choices=POLICIES, default='per_round')
    parser.add_argument('--all-specs', action='store_true', help='勾选全部视频和图片规格')
    parser.add_argument('--specs', help='逗号分隔的规格列表，例如 '
                                       '1920x1080@60fps:30s,image:Default')
    args = parser.parse_args(argv)
    if args.simulate and (args.phone or args.glasses):
        parser.error('--simulate 与真机参数不能同时使用。')
    if not args.simulate and not (args.phone and args.glasses):
        parser.error('真机运行需要同时提供 --phone 和 --glasses；只做模拟请加 --simulate。')
    device_run = not args.simulate
    try:
        specs = parse_specs(args)
        steps = build_plan(specs, args.rounds, args.policy)
    except ValueError as error:
        parser.error(str(error))
    meta = {'mode': 'device' if device_run else 'simulate', 'model': 'G7',
            'phone': args.phone or '', 'glasses_name': args.glasses or '未连接设备（模拟）',
            'policy': args.policy, 'policy_label': POLICY_LABELS[args.policy],
            'rounds': args.rounds, 'specs': [spec.to_dict() for spec in specs],
            'plan': plan_totals(steps), 'verify_counts': True}
    folder = run_folder(ROOT, '模拟' if not device_run else '命令行')
    emit = lambda kind, detail: print(format_event(kind, detail), flush=True)
    print(describe_plan(steps), flush=True)
    if device_run:
        outcome = run_device(ROOT, args.phone, args.glasses, steps, meta, folder,
                             emit=emit, stop=threading.Event())
    else:
        outcome = run_simulated(steps, meta, folder, emit=emit, stop=threading.Event())
    print(f'状态：{outcome.status}；目录：{folder}', flush=True)
    print(json.dumps(outcome.totals, ensure_ascii=False), flush=True)
    return 0 if outcome.status == 'COMPLETED' else 1


def main():
    argv = sys.argv[1:]
    if argv:
        sys.exit(cli())
    app = StressApp(ROOT)
    app.mainloop()


if __name__ == '__main__':
    main()

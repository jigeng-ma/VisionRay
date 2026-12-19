# G7 App 启停压测

每轮强杀 App 进程，再重新启动，检查首页是否回到「眼镜名 + 电量」，记录回连耗时、设备名和电量。

不依赖 Appium，直接用 adb + `uiautomator dump` 读首页，避免和工作台抢 UiAutomator。手机和眼镜都不写死：手机从 adb 设备列表选，眼镜以首页实际显示为准。

## 运行前

1. 已完成环境配置：`压测\媒资导入压测\环境配置.cmd`。
2. 手机开启 USB 调试并授权；APP 已登录，眼镜已在 APP 内绑定成功。
3. 首页能正常显示「眼镜名 + 电量」。
4. 跑之前关闭工作台/Appium（不要和其他用 UiAutomator 的工具同时跑）。

## 启动

双击 `运行APP启停压测.cmd`。

查看当前首页状态：`scan设备.cmd`；检查 adb/手机/APP：`环境检查.cmd`。

命令行：

```powershell
..\..\.venv\Scripts\python.exe app_restart_stress.py run --out runs
..\..\.venv\Scripts\python.exe app_restart_stress.py scan
..\..\.venv\Scripts\python.exe app_restart_stress.py check
```

## 配置

改 `config.txt`，不要改 .cmd：

| 配置 | 说明 |
| --- | --- |
| `rounds` | 跑多少轮 |
| `device` | 多台手机在线时填序列号；只插一台留空 |
| `glasses` | 一般留空；需要限定时填名称或尾号，例如 `DPVR G7_CC2A` 或 `CC2A` |
| `timeout_seconds` | 启动后等首页出现「眼镜名 + 电量」的超时，默认 60 秒 |
| `poll_seconds` | 轮询间隔，默认 0.5 秒 |
| `cooldown_seconds` | 杀进程后、启动前等待，默认 1 秒 |

## 判定

每轮：

1. `am force-stop` 杀 App；进程仍在则 `kill -9` 兜底。
2. 重新启动 App。
3. 轮询首页，出现 `devices_title` 的眼镜名 + `tv_battery_percent` 的电量即 PASS。
4. 只出现眼镜名、没有电量记为 FAIL（业务层未就绪）；超时也记 FAIL，继续下一轮。

判定不依赖界面语言，也不依赖蓝牙 ACL 是否连上；电量是 App 通过蓝牙从眼镜读到的实时值。

## 结果

每次运行生成 `runs\日期时间\`：

| 文件 | 内容 |
| --- | --- |
| `report.json` | 每轮状态、回连耗时、设备名、电量、失败原因和汇总 |
| `report.csv` | 同样内容的表格，Excel 可直接打开 |
| `report.xlsx` | Excel 汇总和每轮结果（未装 openpyxl 时跳过） |
| `evidence\round_XX\` | 该轮最后的 UI XML，失败时的截图和 round.json |

控制台每轮一行：

```text
第 1 轮：PASS | 杀进程 force-stop | 回连 8123 ms | 设备 DPVR G7_CC2A | 电量 98%
```

全部轮次 PASS 时退出码 0，否则 1。

## 边界

- 只做检测：不安装/卸载 App、不修改绑定、不清理数据。
- 眼镜必须已经在 APP 内绑定；未绑定时首页没有眼镜名，会判 FAIL。
- 不采集蓝牙 HCI/btsnoop；需要协议层日志时用 Frames 回连压测那套工具。
- 首页保留滚动位置时脚本会自动向下滑一次回到顶部；仍读不到会保留 UI XML 便于排查。

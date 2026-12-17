---
name: tattoo-print-prep
description: 用本地 image-dpi-mm 脚本加工已有纹身贴图案。用于批量去白底、裁留白、按尺寸表设置真实 DPI、制作无编码图、2mm 镜像编码图、图案尺寸图、纸张加1cm尺寸图和 4000×4000 标准画布产品图，也可从无编码版单独补做。适用于 WorkBuddy 和 Codex。
---

# 纹身贴制图与印刷排版

只处理用户指定的已有图案，保留文字、配色和文件主名。用户要求用本地脚本时直接使用随包入口，不重绘、不改原图。用户只要检查或计划时只预检。不得因运行本技能而同步飞书、上架、上传或另外整理套图。

## 选择任务

- 原图做全套时，默认包含以下五种 PNG。只做部分时用 `--only` 加空格分隔的版本名。原图预处理会在内存中完成，无须先把中间图写到库中。
- 现成无编码 PNG 补做时，加 `--ready --only` 并列出需要的派生版本。直接沿用原 DPI 与透明边缘，不再裁剪。该模式不读表、不写 free，不接受带编码成品作为原图。
- 以用户当前指定的路径、批次、尺寸和版本为准。共享库中只选用户指定的批次或单个文件，不要把示例 YY 用作其他订单的默认值。缺少必要的来源或命名规则时先核实。

| 版本名 | 做法 | 默认位置 |
|---|---|---|
| free | 去白、紧裁、等比设 DPI | `V:\无编码版\编码.png` |
| code | 2 mm 黑色镜像完整编码，优先放安全空位，必要时在底部加约 7 mm 透明区 | `V:\排版图片_2mm编码版\编码.png` |
| original | 标注实际图案宽高，1000 × 1000 | `V:\尺寸图\图案尺寸\前缀\编码_尺寸图.png` |
| padded | 展示四周各加 5 mm 的纸张，宽高各增加 1 cm | `V:\尺寸图\纸张尺寸\前缀\编码_尺寸图_加1cm.png` |
| canvas | 无编码图按实物尺寸等比居中，透明背景，4000 × 4000，300 DPI | `V:\1.产品图\批次\编码.png` |

两套尺寸图均基于无编码图，标注 cm 和 inch，不含编码区。按项目规则，字母前缀后直接跟数字的尺寸图按前缀归档，含下划线的 CSBZE_YY00003 归入“未分类”，产品图批次为 YY。

## Windows 本地执行

在 PowerShell 中按当前加载的 SKILL.md 所在目录定位脚本。以下用 WorkBuddy 举例。Codex 请改用 `$HOME\.codex\skills\tattoo-print-prep` 或自定义的 `$env:CODEX_HOME\skills\tattoo-print-prep`。从仓库安装器生成的 python.txt 读取本机独立环境路径。

```powershell
$skill = Join-Path $HOME '.workbuddy\skills\tattoo-print-prep'
$entry = Join-Path $skill 'scripts\prepare.py'
$runtime = Join-Path $skill 'scripts\python.txt'
$py = if (Test-Path -LiteralPath $runtime) {
    (Get-Content -LiteralPath $runtime -Encoding UTF8 -Raw).Trim()
} else {
    (Get-Command python.exe -ErrorAction Stop).Source
}
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
& $py -I -B -X utf8 -c "import sys,PIL,openpyxl; assert sys.version_info >= (3,11) and (PIL.__version__, openpyxl.__version__) == ('13.0.0', '3.1.5'); print(sys.executable)"
if ($LASTEXITCODE -ne 0) { throw '请按 scripts/requirements.txt 准备独立 Python 运行环境' }
```

本包内含处理模块，不依赖 Qt。若通过技能目录直接安装且没有可用依赖，在用户同意安装时用 Python 3.11 以上版本（推荐 3.12）执行以下命令。运行前核实本次输入、尺寸表与输出路径，不假设不同电脑的映射盘相同。

```powershell
$venv = Join-Path $env:LOCALAPPDATA 'imagedpi\manual-13'
py -3.12 -I -m venv $venv
if ($LASTEXITCODE -ne 0) { throw '请检查 Python 版本' }
$py = Join-Path $venv 'Scripts\python.exe'
& $py -I -m pip install --only-binary=:all: -r (Join-Path $skill 'scripts\requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '依赖安装失败' }
Set-Content -LiteralPath $runtime -Value $py -Encoding UTF8
```

## 运行与验证

1. 组成参数。第一个参数是源目录或单张图片。原图递归扫描，排除“拆分单图”和尺寸图后缀。无编码模式默认只读当前层，要求包含子目录时才加 `--recursive`。`--series YY` 按数字前的批次精确筛选。跳号不补，不自动修图或改名。
2. 先执行不带 `--apply` 的预检。读取返回的 JSON，核对 count、sizes_mm、items 的编码与目标路径及 existing。检查任务到此结束。预检不判断已有文件像素相同，也不保证编码一定能放下。
3. 已明确要求制作且预检符合范围时，用同一组参数追加 `--apply`。大批量执行时等待进程结束。仅预检成功不能报告成品已完成。

```powershell
# 以下参数按任务任选一组。将示例路径和批次换成本次实际值。
$jobArgs = @('D:\素材\原图','--series','YY','--book','D:\素材\尺寸表.xlsx','--root','D:\成品')
# $jobArgs = @('V:\无编码版','--series','YY','--ready','--only','canvas')
# $jobArgs = @('V:\无编码版','--series','YY','--ready','--only','code','original','padded')
# $jobArgs = @('V:\无编码版\CSBZE_YY00003.png','--ready','--only','original','canvas','--root','D:\试制')
$raw = & $py -I -B -X utf8 $entry @jobArgs
if ($LASTEXITCODE -ne 0) { throw ($raw -join [Environment]::NewLine) }
$plan = $raw | ConvertFrom-Json
$plan | Select-Object mode,count,sizes_mm
$plan.items | Select-Object code,mm,existing,paths
```

正式制作时在同一终端继续执行。

```powershell
$raw = & $py -I -B -X utf8 $entry @jobArgs --apply
if ($LASTEXITCODE -ne 0) { throw ($raw -join [Environment]::NewLine) }
$result = $raw | ConvertFrom-Json
$result | Select-Object mode,count,created,reused
$result.items | Where-Object placement -eq 'external_bottom_fallback' | Select-Object code,code_mm
```

- `--book` 默认使用 `O:\尺寸-资料-上架.xlsx`。取编码第 5 个字符查 B 列，以 F、G 较大值（cm）作为裁后长边。各表同码长边冲突时核实 `--sheet`，不自行猜值。用户明确要求统一长边时可用 `--long-cm 7` 跳过表格。工作簿只作数据源。
- `--ready` 预检的 `sizes_mm` 为空，逐款宽高在 `items[].mm`，单位为毫米。
- `--root 'D:\试制'` 替换 V 盘根路径，保留相对子目录。`--canvas-dir` 直接指定产品图文件夹，不再追加批次。方形画布可用 `--canvas-size 4000 --canvas-dpi 300`。无法从编码推断批次时必须指定产品图目录或不选画布。
- 成品先在临时目录校验，目标已有文件只有像素、格式和适用的 DPI 一致才会复用。异名同码、目标冲突或无有效尺寸时报告错误，不覆盖或删除。发布中断时核对 verified 及磁盘现状后可用相同参数重试。汇报实际款数、新增和复用数量、输出路径、底部加区及异常项。

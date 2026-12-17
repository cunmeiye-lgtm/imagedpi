# 纹身贴制图与印刷排版

`tattoo-print-prep` 是一个供 Windows 版 WorkBuddy 和 Codex 使用的本地技能。它读取已有图案和尺寸表，批量制作五种 PNG，也能从带 DPI 的无编码图单独补做。

| 版本 | 输出内容 |
| --- | --- |
| 无编码图 | 去白底、裁掉留白、按实物长边设定 DPI |
| 有编码图 | 约 2 mm 镜像编码，优先利用图案空位，放不下时在底部加透明区 |
| 图案尺寸图 | 1000 × 1000，标注图案的厘米和英寸尺寸 |
| 纸张尺寸图 | 四周各留 5 mm，宽高各加 1 cm |
| 标准画布产品图 | 4000 × 4000，300 DPI，等比居中、透明背景 |

## 安装到新电脑

需要 Windows 和带 pip、venv 的 Python 3.11 或更高版本，推荐 [Python 3.12](https://www.python.org/downloads/windows/)。首次安装会联网下载依赖。图像处理在本地进行，无需上传图片或登录第三方服务。

1. [下载 GitHub ZIP](https://github.com/cunmeiye-lgtm/imagedpi/archive/refs/heads/main.zip)，解压并打开有 `install.py` 的文件夹。
2. 在这个文件夹打开 PowerShell，按需要选一条命令。如果电脑没有 `py` 启动器，改用已安装的 `python.exe` 路径替换 `py -3.12`。
3. 安装完成后重新打开客户端并新建会话。试用下方的预检示例。

```powershell
# WorkBuddy
py -3.12 -I -X utf8 install.py --target workbuddy

# Codex
py -3.12 -I -X utf8 install.py --target codex

# 同时安装到两个客户端
py -3.12 -I -X utf8 install.py --target both
```

也可以直接告诉本机助手：

> 请从 https://github.com/cunmeiye-lgtm/imagedpi 安装 tattoo-print-prep 到当前客户端，按 README 使用仓库根目录的 install.py，验证脚本能运行，不处理业务图片。

安装器在当前用户的 `%LOCALAPPDATA%\imagedpi` 下准备独立环境，把技能复制到以下目录。安装后可以移走下载的仓库副本。

- WorkBuddy 使用 `%USERPROFILE%\.workbuddy\skills\tattoo-print-prep`。
- Codex 使用 `%CODEX_HOME%\skills\tattoo-print-prep`，未设置时使用 `%USERPROFILE%\.codex\skills\tattoo-print-prep`。

如果已有同名技能，安装器会停止，保留原目录。可只安装未安装的客户端。升级前将旧技能备份到技能目录以外，再安装新版。不要把其他电脑生成的 `python.txt` 或虚拟环境复制到新电脑。

通过 Codex 内置技能安装器时，仓库路径为 [skills/tattoo-print-prep](skills/tattoo-print-prep)。该方式仅复制技能文件，仍需按 [SKILL.md](skills/tattoo-print-prep/SKILL.md#windows-本地执行) 配置本机 Python 依赖。

## 使用示例

把下面的路径和批次替换为本机实际值。可以先让客户端只检查，不写成品。

> 用 tattoo-print-prep 预检 D:\素材\原图 里的 YY 系列，按 D:\素材\尺寸表.xlsx 计算真实尺寸，输出根目录设为 D:\成品。先只报数量和尺寸，不生成文件。

> 按刚才的预检方案制作全套，跳过拆分单图。

> 用 D:\成品\无编码版 里的 YY 系列补做 4000×4000、300 DPI 的标准画布，放进 D:\产品图\YY。

### 尺寸与文件名

例如 `CSBZE_YY00003.png` 的第 5 个字符为 E，批次为 YY。工作簿的 B 列填字母，F、G 列填正数，单位是厘米。若 F 为 3、G 为 15，去白裁剪后的图案长边为 15 cm，短边按图案比例计算。原图去白会影响接近白色的细节，建议先抽样检查。

- 工作簿和原图需自备。默认尺寸表为 `O:\尺寸-资料-上架.xlsx`，默认输出根目录为 `V:\`。新电脑无对应映射盘时，用 `--book` 和 `--root` 指定本机路径。也可明确指定统一长边厘米数，不依赖表格。
- 程序默认只预检。仅带 `--apply` 时才写成品。正式执行会先在临时目录验证，再写入目标。已有相同结果可复用，冲突时保留旧文件。
- 更多参数及每种成品的目录规则见 [技能说明](skills/tattoo-print-prep/SKILL.md)。

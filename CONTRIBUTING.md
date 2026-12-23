# 贡献指南（Contributing）

感谢你关注并参与改进 `viral-copy-storyboard-cloner`！在提交 Issue 或 Pull Request 前，请遵守以下规范：

## 1. 隐私与版权红线
- **严禁上传真实第三方广告视频原片（`.mp4` / `.mov`）或未授权商业素材**。仓库内所有 `examples/` 与 `tests/` 仅允许使用 100% 人工编写的虚构合成数据（使用 `example.invalid` 或 `000-0000` 等占位联系方式）。
- **严禁包含个人隐私或本机路径**：提交前请检查所有文本与脚本，不得包含本机绝对路径（如 `/Users/...`、`C:\Users\...`）、API Key、Token、真实企业内部报价或客户联系方式。

## 2. 跨平台兼容要求（macOS & Windows）
- 所有 Python 脚本必须同时兼容 **macOS（`python3`）** 与 **Windows（`python` / `py -3`）**。
- 控制台标准输出必须兼容 Windows 中文版默认的 `cp936 (GBK)` 编码环境，不得因输出特殊符号或多语种字符抛出 `UnicodeEncodeError`。
- 禁止使用在 Windows 上行为不一致的进程替换调用（如 `os.execve`），统一使用 `subprocess.run`。

## 3. 提交前必跑回归测试
在仓库根目录运行以下命令，确保全部单元测试零报错通过：

```bash
# macOS / Linux
python3 -m unittest discover -s tests -v

# Windows
python -m unittest discover -s tests -v
```

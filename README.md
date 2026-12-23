# 全行业爆款文案与海外广告分镜 1:1 复刻 Skill (`viral-copy-storyboard-cloner`)

**1:1 Viral Copywriting & Overseas Ad Storyboard Cloner Skill for Codex & Antigravity (macOS & Windows)**

面向全行业实体老板、工厂负责人、外贸操盘手与短视频创作者的 AI 编导级 Skill：给一条同行或跨行业的爆款口播文案 / 海外投流广告视频（`.mp4` 或外语文案），AI 自动扮演**金牌编导与营销军师**——先拆穿原稿核心理念（魂），主动提供 **2～3 套跨界选题与写稿嫁接思路建议**，根据原稿独有的段落槽位**动态推导提问**，通过三重代码铁闸 **逐段、逐句、1:1 复刻原爆款框架精髓**，并自动生成带参考画面的 **WPS / Excel 实拍分镜头脚本**。

> **English Summary**: An agent skill for OpenAI Codex and Google Antigravity that turns any high-performing short-video script or overseas direct-response video ad (e.g., Meta Ad Library `.mp4`) into a 1:1 structurally faithful, original script for your own industry and target country/language—complete with dynamic slot-driven interviewing, director-level angle proposals, a triple-gate length/paragraph fidelity ruler (`93%–100%`), and an auto-generated `.xlsx` shooting storyboard with embedded keyframes.

---

## 核心特性（Why This Skill）

1. **双模式一体闭环**
   - **模式 ①：国内个人 IP 文案**（抖音 / 视频号口播）：同行防洗稿重构、异业锁句式平移痛点，输出零标签提词器直录稿 + 逐段骨架对照表 + 备选前 3 秒钩子。
   - **模式 ②：扒海外爆款投流广告**（Facebook / TikTok 买量视频或文案）：完整提取英文原稿与保真中文翻译（兼容有人口播片与纯音乐屏幕大字爽片），**主动询问投放目标国家并切换为当地地道母语**（英 / 西 / 阿 / 葡 / 俄 / 法 / 德等 + 中文审阅版），附赠 FB 广告后台帖子正文（Primary Text）与按钮标题（Headline）。
2. **拒绝固定死问卷 · 动态槽位推导 + 编导军师参谋**
   - 严禁“卖啥产品、勾 ABCD 卖点”式的机械填表；根据每篇原稿独有的故事桥段、实测高潮与复购心机动态推导信息缺口，主动策划 **2～3 套跨界嫁接思路建议**。
   - 第一人称背景**零脑补**，外部政策/关税新闻与行业技术标准**自动联网核查纠偏**。
3. **三重物理代码铁闸（`scripts/length_ruler.py`）**
   - 硬性锁死 **① 总字/词数在原稿 `93.0% ～ 100.0%`（严禁啰嗦膨胀或砍半脱水）**、**② 自然段数量与原稿 100% 一致（合并段落写成普通软文直接报错拦截）**、**③ 单段长度比例均衡（偷工减料丢掉某段骨架直接报错拦截）**。
4. **先审文案、二次确认后生成带图 WPS / Excel 分镜头脚本（`scripts/build_storyboard_excel.py`）**
   - 表格**最上方**并排置顶「改写后目标外语全文 + 改写后中文全文 + FB 后台帖文」，**正下方**紧跟逐镜实拍分镜头脚本（含原片参考构图截图、景别运镜、动作道具、屏幕花字、双语台词与实拍避坑提示）。
   - **macOS & Windows 双系统加固**：兼容 Windows 注册表迁移桌面（D/E 盘桌面、OneDrive 桌面）、`cp936 (GBK)` 控制台、记事本 `UTF-8-BOM / GB18030` 编码、文件名非法字符清洗及无第三方包裸机零依赖 `.xlsx` 兜底出表。

---

## 一键安装（Installation）

将本仓库克隆或解压为 `viral-copy-storyboard-cloner` 文件夹，放入对应 AI 客户端的全局 `skills` 目录：

- **Codex 全局技能目录**
  - macOS / Linux：`~/.codex/skills/viral-copy-storyboard-cloner`
  - Windows：`C:\Users\<你的用户名>\.codex\skills\viral-copy-storyboard-cloner`
- **Antigravity 全局技能目录**
  - macOS / Linux：`~/.gemini/config/skills/viral-copy-storyboard-cloner`
  - Windows：`C:\Users\<你的用户名>\.gemini\config\skills\viral-copy-storyboard-cloner`

### 安装可选 Python 依赖（启用高清视频截图嵌入 Excel）

- **macOS / Linux**（系统自带 `AVFoundation` 零依赖抽帧，只需安装表格与图片库）：
  ```bash
  python3 -m pip install -r requirements.txt
  ```
- **Windows（PowerShell / CMD）**：
  ```powershell
  python -m pip install -r requirements.txt
  ```
  *(注：即使在未安装任何第三方 pip 包的裸机上，建表脚本也会自动启用纯标准库 OpenXML 引擎生成完整双页签 `.xlsx` 分镜头表，绝不报错崩溃。)*

---

## 30 秒本地体验脚本与自测（Quick Verification）

本仓库 `examples/` 内置了 100% 虚构合成的测试样稿与分镜头配置，可在终端直接验证脚本运行：

### macOS / Linux

```bash
# 1. 验证三重字数与段落骨架卡尺
python3 scripts/length_ruler.py --orig examples/sample_orig_en.txt --rewrite examples/sample_rewrite_en.txt

# 2. 生成一份示例分镜头 Excel（测试模式不自动弹窗）
python3 scripts/build_storyboard_excel.py --spec examples/sample_storyboard_spec.json --out sample_output.xlsx --no-desktop-copy --no-open

# 3. 运行全量跨平台单元测试
python3 -m unittest discover -s tests -v
```

### Windows（PowerShell / CMD）

```powershell
python scripts/length_ruler.py --orig examples/sample_orig_en.txt --rewrite examples/sample_rewrite_en.txt
python scripts/build_storyboard_excel.py --spec examples/sample_storyboard_spec.json --out sample_output.xlsx --no-desktop-copy --no-open
python -m unittest discover -s tests -v
```

---

## 仓库目录结构

```text
viral-copy-storyboard-cloner/
├── SKILL.md                          # 核心技能规范（四阶编导引擎与双模式标准流）
├── agents/
│   └── openai.yaml                   # Codex 侧边栏展示卡片与默认唤起提示词
├── scripts/
│   ├── length_ruler.py               # 三重字/词数与段落骨架卡尺校验器
│   ├── inspect_video.py              # 跨平台 1秒1帧视频探针与时间戳分镜网格生成器
│   └── build_storyboard_excel.py     # 跨平台分镜头 Excel 构建器与 WPS/Excel 启动器
├── examples/                         # 虚构合成示例数据（零真实商家隐私）
├── tests/                            # 自动化跨平台回归测试套件
├── requirements.txt                  # Python 可选增强依赖
├── CONTRIBUTING.md                   # 贡献规范
├── VERSION                           # 版本号
└── LICENSE                           # MIT 开源许可证
```

## 免责声明（Disclaimer）

本工具仅用于辅助拆解公开短视频/广告的叙事节奏与实拍镜头编排，并引导创作者结合自身真实产品与合规事实产出原创内容。使用者在发布内容或投放广告前，应自行核实所在平台规则、目标市场广告法规及产品参数的真实性，不得直接搬运他人受版权保护的音视频原片或作虚假夸大宣传。

## License

[MIT License](LICENSE) © 2026 Zhang Hongsheng

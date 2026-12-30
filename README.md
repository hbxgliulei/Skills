# WorkBuddy Skills 技能库

本仓库是 WorkBuddy 个人技能集合，每个子目录为一个独立技能。技能以 SKILL.md 为核心（含元数据与使用说明），可附带脚本、参考资料与资源文件。

## 技能列表

| 技能 | 说明 |
|------|------|
| [book-character-network](book-character-network/) | 书籍人物关系网络分析与可视化（人物识别、共现分析、关系网络图） |
| [epub-fixer](epub-fixer/) | EPUB 微信读书体检与修复：超长段拆分、并章、目录重建、封面多重登记与 base64 插图落地，只调结构不改字，带字数全等校验 |
| [gonggong-jigou-jieneng-zhengce](gonggong-jigou-jieneng-zhengce/) | 公共机构节能降碳政策检索与归档：中央到省市三级发文检索、文号核验、清单编制，输出带文号命名的 PDF 包与文件清单（标注原件/正式文本/官网全文/汇编四种文本等级） |
| [gongwen-paiban](gongwen-paiban/) | 公文自动排版（方正小标宋/仿宋/黑体/楷体，符合行文格式标准），并自动将英文双引号规范为中文引号（Create 模式内置 smartQuotes；已有 docx 用 scripts/convert_quotes.py） |
| [guowang-writing](guowang-writing/) | 国网公文写作：按国家电网体系公文风格撰写调研报告、会议材料（工作报告/领导讲话/季度推进会讲话/专题报告/表态发言/总结讲话）、情况汇报材料，内嵌对仗标题公式、数据写法与风格自检脚本 |
| [life-decision-guide](life-decision-guide/) | 人生决策问答：内置《高性价比人生指南》全书 34 节 630 条建议（离线检索脚本），按成本/收益/证据等级 A/B/C 排序回答"该不该做、值不值、怎么选、犯不犯法"，每条注明出处 |
| [policy-search-archive](policy-search-archive/) | 全领域政策检索与归档：按效力位阶（法律/行政法规/部门规章/地方性法规/政府规章/规范性文件/规划/标准/公告）检索核验文号与时效，先出可圈选清单，再下载整理为带文号命名的 PDF 与文件清单 |
| [ppt-master](ppt-master/) | 源文档（PDF/DOCX/URL/Markdown）转多格式 SVG 内容演示系统 |
| [rmrb-fetch](rmrb-fetch/) | 人民日报数字报抓取：单日/批量/断点续传/词频统计 |
| [toulmin-analysis](toulmin-analysis/) | 图尔敏论证拆解：六要素模型（主张/依据/正当理由/支撑/限定/反驳）逐单元拆解文章论证结构，输出 SVG 结构图、八维加权评分（Warrant 权重 2.0）、17 条逻辑病症诊断与改写建议，支持拆解/评价/迁移/对比四模式 |
| [workplace-old-fox](workplace-old-fox/) | 职场生存判断：由《老狐狸经》蒸馏的 7 个能力（向上读人、安全进言、利害表达、自保留余地、降低威胁感、小人识别、带人激励），每个能力带明确边界与反场景 |
| [zhengcejiedu](zhengcejiedu/) | 政策溯源与图解：四层政策源检索、原文逐字核对、A/B/C 可信度分级，输出一页 A4 对照表与高分辨率图片 |

## 安装方式

将技能目录复制到用户级技能目录（跨项目可用）：

```bash
cp -r <skill-name> ~/.workbuddy/skills/
```

或复制到项目级技能目录（随项目共享给协作者）：

```bash
cp -r <skill-name> .workbuddy/skills/
```

## 技能目录结构

```
skill-name/
├── SKILL.md          # 必需：YAML frontmatter（name/description）+ 使用说明
├── README.md         # 可选：项目介绍
├── scripts/          # 可选：可执行脚本（Python/Bash 等）
├── references/       # 可选：参考资料（按需加载进上下文）
└── assets/           # 可选：输出用资源（模板、图标、字体等）
```

SKILL.md 的 YAML frontmatter 必须包含：

- `name`：技能名（小写连字符）
- `description`：技能用途与触发场景，第三人口吻（"This skill should be used when..."）
- `agent_created: true`：标记为可被 SkillManage 管理维护

## 维护约定

- 每个技能独立一个子目录，仓库根目录不放置散文件
- 新增技能时补齐 SKILL.md 与 README.md
- 技能升级后重新打包（zip）并同步更新
- 遵守各技能数据源的版权声明，抓取类数据勿用于商业用途

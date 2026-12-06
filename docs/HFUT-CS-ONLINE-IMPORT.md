# HFUT-CS-Online 外部知识源导入

KnowTrace 可从 [HFUT-CS-Online](https://saltgardenia.github.io/HFUT-CS-Online/) 导入结构化课程讲义。

## 支持范围

导入器提供 32 门具有结构化章节模块的课程，按上游学期和课程名选择。只有附件文件清单、没有结构化章节正文的课程暂不出现在知识点导入列表中。

数据从上游公开 GitHub 仓库的 allow-list TypeScript 章节模块读取。导入器只解析目录（TOC）和章节 HTML 文本，不执行上游代码，也不下载课件附件或题库。

## 使用

1. 在 KnowTrace 打开目标本地课程，进入「课程内容 → 外部知识源」。
2. 选择目标本地课程和上游课程。
3. 点击「检查课程内容」，核对章节、知识点、新增、重复和上游更新数量。
4. 确认后导入。新知识点以 pending 状态进入审核；同一目标章节内名称一致的知识点会复用已有记录。
5. 再次检查可识别新增或更新的上游内容。更新只追加新的来源证据，不覆盖本地知识点名称、摘要、审核决定或学习记录。上游已移除的项目会标记为缺失，不会删除本地知识点。

## 数据来源与署名

- 上游项目：SaltGardenia/HFUT-CS-Online
- 站点：https://saltgardenia.github.io/HFUT-CS-Online/
- 源码：https://github.com/SaltGardenia/HFUT-CS-Online
- 仓库许可证：Apache License 2.0
- 每份导入来源文档和知识点证据均保留上游 GitHub 文件链接、课程名、章节标题、版本指纹和许可证标识。

上游仓库可能更新章节结构或文件路径。若无法解析或获取上游文件，导入会失败并提示错误，不会写入半成品数据。

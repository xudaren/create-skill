前馈（Guides）-行动（Action）-反馈（Sensors）-转向（Steering）的四步循环。

- 前馈（Guides）：行动前预判错误，交代上下文、方法、边界、格式；
- 行动（Action）：在前馈约束下执行；
- 反馈（Sensors）：行动后观察可观测信号，对照验收条件；
- 转向（Steering）：通过→标记完成；不通过→修正或换法重试；自救无效→上报外层。

## 原始出处

- **概念来源**：Birgitta Böckeler, [*Harness engineering for coding agent users*](https://martinfowler.com/articles/harness-engineering.html), martinfowler.com, 2026-04-02（初稿 2026-02-17）：Guides（前馈控制，行动前引导，提高一次做对的概率）、Sensors（反馈控制，行动后观察并帮助自我纠正）、Steering Loop（人通过迭代调整 harness 来驾驭 Agent 的闭环）。亦见 [Steering Loop, Encyclopedia of Agentic Coding Patterns](https://aipatternbook.com/steering-loop)。
- **中文术语与四步**：徐昊《Agent 驾驭工程之美》（极客时间，2026）第 1–4 讲，内层操控循环（Steering Loop）提供前馈控制（Guides）与反馈控制（Sensors），驾驭 Agent 的自我纠正循环；[02｜四个子系统](https://time.geekbang.org/column/article/1007826)、[04｜封装技能：把操控循环装进 SKILL](https://time.geekbang.org/column/article/1009998)。
- **概念背景**：前馈／反馈控制源于控制论（Norbert Wiener, *Cybernetics*, 1948）。
- **本文改写**：四步的分工细节（如“自救无效→上报外层”）及在知行框架中作为内层循环的定位，为本框架的落地整理。
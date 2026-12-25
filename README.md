# create-skill

元技能：按团队固定格式新建、修改或评审技能。

- `SKILL.md`：技能定义、P→D→C→A 关键任务表与校验闸门
- `assets/技能模板.md`：新建/修改用的五段模板
- `references/写作要点与反例.md`：写作要点、反例与判断法
- `scripts/validate_skill.py`：结构烟雾测试（Python 3.7+）

用法：

```bash
python scripts/validate_skill.py <技能目录> [更多技能目录...]
python scripts/validate_skill.py <技能目录> --strict
python scripts/validate_skill.py <技能目录> --check-scripts
python scripts/validate_skill.py . --check-own-frontmatter
python scripts/validate_skill.py <技能目录> --allow-no-description
python scripts/validate_skill.py --self-test
```

退出码：`0` 通过（可能含警告）；`1` 有错误，或 `--strict` 下存在警告；`2` 技能目录或 SKILL.md 无法读取（含非 UTF-8）。

`meta-abstract-model/` 是框架参考（元抽象模型笔记），不属于技能运行时资源；`--check-own-frontmatter` 只用于检查本技能自己的平台专属字段。
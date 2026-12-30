"""P2 巨型文件拆分守卫：种子目录数据独立成组件。

seed.py 此前 2299 行，演示账号编排、管理员 bootstrap 与字典/菜单/
岗位/低代码模板等目录数据全挤在一个文件里。本轮把目录类种子
（字典、菜单按钮、品牌更新、菜单、岗位、低代码模板、租户菜单）
拆到 iam_service.seed_catalog，seed.py 只保留 bootstrap 与演示数据
编排；seed 模块继续以原私有名字 re-export，既有调用路径不变。
"""

import inspect
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "services/iam-service/src/iam_service/seed.py"

CATALOG_NAMES = (
    "seed_dictionaries",
    "seed_menu_buttons",
    "apply_generic_branding_updates",
    "seed_menus",
    "seed_positions",
    "seed_lowcode_menus_and_templates",
    "seed_tenant_menus",
)


def test_seed_catalog_is_standalone_component() -> None:
    from iam_service import seed_catalog

    for name in CATALOG_NAMES:
        func = getattr(seed_catalog, name, None)
        assert func is not None, f"seed_catalog 缺少 {name}"
        assert inspect.iscoroutinefunction(func), f"{name} 应为异步种子函数"


def test_seed_reexports_and_shrinks() -> None:
    from iam_service import seed, seed_catalog

    # 兼容既有内部调用：seed 上的私有名字与目录组件是同一对象。
    assert seed._seed_dictionaries is seed_catalog.seed_dictionaries
    assert seed._seed_menus is seed_catalog.seed_menus
    assert seed._seed_positions is seed_catalog.seed_positions
    assert seed._seed_lowcode_menus_and_templates is seed_catalog.seed_lowcode_menus_and_templates
    assert seed._seed_tenant_menus is seed_catalog.seed_tenant_menus
    assert seed._apply_generic_branding_updates is seed_catalog.apply_generic_branding_updates

    line_count = len(SEED.read_text(encoding="utf-8").splitlines())
    assert line_count < 1200, f"seed.py 仍有 {line_count} 行，拆分未生效"


def test_seed_entrypoints_unchanged() -> None:
    from iam_service import seed

    assert inspect.iscoroutinefunction(seed.seed_demo_data)
    assert inspect.iscoroutinefunction(seed.bootstrap_platform_admin)

"""P2 巨型文件拆分守卫：IoT 的请求/响应模型与展示组装独立成组件。

main.py 此前 2370 行，路由、种子、MQTT、模型、展示组装全挤在一个文件里，
改任一端点都要在巨型文件里定位。本轮把纯数据契约（Pydantic 模型）与
无副作用的展示组装函数拆到 iot_service.schemas，main 只保留运行时与路由；
main 继续 re-export 这些名字，既有调用方与测试导入路径不变。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOT_MAIN = ROOT / "services/iot-service/src/iot_service/main.py"


def test_iot_schemas_is_standalone_component() -> None:
    from iot_service import schemas

    for name in (
        "PageOut",
        "PluginOut",
        "ProductCreate",
        "DeviceCreate",
        "DeviceDetailOut",
        "TelemetryIn",
        "MqttTestPayload",
        "plugin_out",
        "dev_list_item",
        "dev_out",
        "translate_shadow_items",
        "tsl_events",
        "tsl_services",
        "event_out",
        "service_call_out",
    ):
        assert hasattr(schemas, name), f"iot_service.schemas 缺少 {name}"


def test_iot_main_reexports_and_shrinks() -> None:
    import iot_service.main as iot_main
    from iot_service import schemas

    # 兼容既有导入路径：main 上的名字与 schemas 组件是同一对象。
    assert iot_main.DeviceCreate is schemas.DeviceCreate
    assert iot_main.PageOut is schemas.PageOut
    assert iot_main._dev_out is schemas.dev_out
    assert iot_main._translate_shadow_items is schemas.translate_shadow_items

    line_count = len(IOT_MAIN.read_text(encoding="utf-8").splitlines())
    assert line_count < 2100, f"iot main.py 仍有 {line_count} 行，拆分未生效"


def test_presenters_keep_behavior() -> None:
    from iot_service.schemas import translate_shadow_items, tsl_events

    items = translate_shadow_items(
        {"temperature": 36.5, "work_mode": 1},
        {
            "properties": [
                {
                    "code": "work_mode",
                    "name": "工作模式",
                    "data_type": "enum",
                    "enum_specs": [{"value": 1, "label": "自动"}],
                }
            ]
        },
    )
    by_key = {item.key: item for item in items}
    assert by_key["temperature"].label == "温度"
    assert by_key["temperature"].unit == "°C"
    assert by_key["work_mode"].display_value == "自动"
    assert tsl_events({"events": [{"code": "a"}, {"name": "无 code"}, "x"]}) == [{"code": "a"}]

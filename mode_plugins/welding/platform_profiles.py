"""Finite welding integration profiles; controller motion is outside W1."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from mode_plugins.platforms import PlatformSpec


REQUIREMENTS = ("Калибровка камеры и системы координат детали", "Модель робота, инструмент TCP и оснастка",
                "Параметры сварки, подход и отход", "Проверка достижимости и коллизий в симуляции")


def platforms():
    return (
        PlatformSpec("ros2", "ROS 2", QT_TRANSLATE_NOOP("ModePlatforms", "Пакет ROS 2 публикует принятые линии в пикселях. Движение робота требует отдельного адаптера."),
                     artifact_kind="reviewed_pixel_observations",
                     guidance="Экспортировать проверенные наблюдения в ROS 2 как JSON в std_msgs/String. Это сохранённый снимок, не live-поток. Не подставлять пиксели в Pose, Path, JointTrajectory или TF. Планирование потребует калибровки и модели робота, затем отдельной проверки.",
                     requirements=REQUIREMENTS + ("Дистрибутив ROS 2 и контракт принимающего узла",),
                     docs_url="https://docs.ros.org/en/jazzy/"),
        PlatformSpec("abb_robotstudio", "ABB RobotStudio / RAPID",
                     QT_TRANSLATE_NOOP("ModePlatforms", "Данные стыка и задание для подготовки RAPID в RobotStudio после калибровки."),
                     artifact_kind="welding_integration_brief",
                     guidance="Подготовить адаптер в ABB RobotStudio для нужной версии RobotWare. После калибровки определить tooldata, wobjdata и robtarget, проверить конфигурации и внешние оси. Выбор Arc-инструкций и параметров сварки согласовать с оборудованием. В текущем пакете только 2D-наблюдения; исполняемого RAPID нет.",
                     requirements=REQUIREMENTS + ("Версия RobotWare и сварочные опции",),
                     docs_url="https://www.abb.com/global/en/areas/robotics/products/software/robotstudio-suite/robotstudio-desktop"),
        PlatformSpec("fanuc_roboguide", "FANUC ROBOGUIDE / WeldPRO",
                     QT_TRANSLATE_NOOP("ModePlatforms", "Данные стыка и задание для подготовки программы в ROBOGUIDE/WeldPRO после калибровки."),
                     artifact_kind="welding_integration_brief",
                     guidance="Подготовить адаптер для точной модели контроллера FANUC и ROBOGUIDE/WeldPRO. После калибровки определить UFRAME, UTOOL, конфигурации поз и сварочный schedule. Наличие ASCII Upload/LS или другого способа загрузки уточнить у владельца контроллера. В текущем пакете только 2D-наблюдения; исполняемой TP/LS программы нет.",
                     requirements=REQUIREMENTS + ("Модель контроллера, опции и формат загрузки",),
                     docs_url="https://www.fanucamerica.com/products/software/robot/roboguide-weldpro"),
    )

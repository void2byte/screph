"""Built-in project runtime recipes; custom project packages are separate."""

from packaging.requirements import Requirement

# Keep these exact seeds aligned with
# requirements/runtime/dependencies/source/{cv,script,ml}.runtime.in. Project
# locking remains independent; the shared uv cache only reuses package data.
CV_REQUIREMENTS = (
    "numpy==1.26.3",
    "Pillow==10.2.0",
    "opencv-python==4.9.0.80",
    "pytesseract==0.3.10",
)
SCRIPT_REQUIREMENTS = (
    *CV_REQUIREMENTS,
    "PyAutoGUI==0.9.54",
    "mss==9.0.1",
    "pywin32==306; sys_platform == 'win32'",
)
AUTOMATION_REQUIREMENTS = (
    "defusedxml==0.7.1",
    "hidapi==0.15.0",
)
ML_REQUIREMENTS = (
    "torch==2.6.0",
    "torchvision==0.21.0",
    "pytorch-ignite==0.5.5",
    "pywin32==312; sys_platform == 'win32'",
    "ultralytics==8.3.181",
    "ultralytics-thop==2.1.6",
    "timm==1.0.26",
    "einops==0.8.1",
    "transformers==4.41.2",
    "huggingface-hub==0.36.2",
    "jsonschema==4.26.0",
    "referencing==0.37.0",
    "sam-2 @ git+https://github.com/facebookresearch/sam2.git@2b90b9f5ceec907a1c18123530e92e794ad901a4",
)


DEFAULT_VERSIONS = {}
for raw in (
    *CV_REQUIREMENTS,
    *SCRIPT_REQUIREMENTS,
    *AUTOMATION_REQUIREMENTS,
    *ML_REQUIREMENTS,
):
    requirement = Requirement(raw)
    if requirement.url is None:
        DEFAULT_VERSIONS[requirement.name] = next(iter(requirement.specifier)).version

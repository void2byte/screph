import pytest

from utils.project_localization import (
    PROJECT_LANGUAGE_CODES,
    project_text,
    validate_project_language,
    validate_project_text_catalogs,
)


def test_project_text_catalogs_have_the_same_keys():
    validate_project_text_catalogs()


@pytest.mark.parametrize("language_code", PROJECT_LANGUAGE_CODES)
def test_project_language_validation_is_exact(language_code):
    assert validate_project_language(language_code) == language_code


@pytest.mark.parametrize("language_code", ("", "en", "de_DE", None))
def test_project_language_does_not_fall_back(language_code):
    with pytest.raises(ValueError, match="Unsupported project language"):
        project_text(language_code, "save_project_path")

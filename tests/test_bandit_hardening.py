from pathlib import Path


def test_bandit_hardening_regressions_are_locked_in():
    main_text = Path("main.py").read_text(encoding="utf-8")
    dev_server = Path("utils/dev_server_launcher.py").read_text(encoding="utf-8")
    update_service = Path("utils/update_service.py").read_text(encoding="utf-8")
    cache_module = Path("llm/core/cache.py").read_text(encoding="utf-8")
    lite_runtime = Path("llm/core/lite_runtime.py").read_text(encoding="utf-8")
    llm_access = Path("llm/core/access.py").read_text(encoding="utf-8")
    llm_catalog = Path("llm/core/catalog.py").read_text(encoding="utf-8")
    search_rebuild = Path("gui/search/_rebuild_data.py").read_text(encoding="utf-8")
    extract_strings = Path(
        "i18n/tools/llm_translator/extract_strings.py"
    ).read_text(encoding="utf-8")
    fix_unfinished = Path(
        "i18n/tools/llm_translator/fix_unfinished_translations.py"
    ).read_text(encoding="utf-8")
    insert_translations = Path(
        "i18n/tools/llm_translator/insert_translations.py"
    ).read_text(encoding="utf-8")

    assert "verify=False" not in main_text
    assert "verify=False" not in dev_server
    assert "_create_unverified_context" not in dev_server
    assert "urlopen(" not in update_service
    assert "urlopen(" not in lite_runtime
    assert "urlopen(" not in llm_access
    assert "urlopen(" not in llm_catalog
    assert "hashlib.sha256(" in cache_module
    assert "hashlib.md5(" not in cache_module
    assert "hashlib.sha1(" not in cache_module
    assert "from defusedxml import ElementTree as ET" in update_service
    assert "from defusedxml import ElementTree as ET" in search_rebuild
    assert "from defusedxml import ElementTree as ET" in extract_strings
    assert "from defusedxml import ElementTree as ET" in fix_unfinished
    assert "from defusedxml import ElementTree as ET" in insert_translations

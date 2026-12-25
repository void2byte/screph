from ide_interaction.codegen.navigation.contracts import ObjectNode, ObjectRef
from ide_interaction.codegen.navigation.index import range_excerpt
from ide_interaction.codegen.navigation.python_resolver import python_links


def aliases():
    run = ObjectNode(ObjectRef("project", "cv_run", "r1"), "Run", aliases=("run:r1",))
    output = ObjectNode(
        ObjectRef("project", "cv_output", '["r1","mask"]'),
        "Mask",
        run.key,
        ("output:r1:mask",),
    )
    return {alias: node for node in (run, output) for alias in node.aliases}


def resolved(text):
    return python_links(text, "program.py", aliases())


def test_resolves_straight_line_aliases_outputs_and_utf16_ranges():
    text = (
        "from cv_methods import CV_METHODS as methods\n"
        "result = methods['run:r1'](image)\n"
        "mask = result['ports']['mask']['value']\n"
        'prefix = "😀"; consume(mask)\n'
    )

    links = resolved(text)

    assert {link.role for link in links} >= {"read", "call", "output_use"}
    use = next(link for link in links if link.anchor.range.start_line == 4)
    assert range_excerpt(text, use.anchor.range) == "mask"
    assert use.anchor.range.start_column == len('prefix = "😀"; consume('.encode("utf-16-le")) // 2 + 1


def test_mutations_rebindings_and_control_flow_fail_closed():
    cases = (
        "from cv_methods import CV_METHODS\nCV_METHODS['run:r1'] = other\nCV_METHODS['run:r1'](image)\n",
        "import cv_methods as module\nmodule.CV_METHODS = other\nmodule.CV_METHODS['run:r1'](image)\n",
        "if enabled:\n    from cv_methods import CV_METHODS as methods\nmethods['run:r1'](image)\n",
        "from cv_methods import CV_METHODS as methods\nfor item in items:\n    methods['run:r1'] = other\nmethods['run:r1'](image)\n",
    )

    for text in cases:
        assert not resolved(text)


def test_result_port_mutation_does_not_leave_an_output_alias():
    text = (
        "from cv_methods import CV_METHODS\n"
        "result = CV_METHODS['run:r1'](image)\n"
        "result['ports'] = other\n"
        "mask = result['ports']['mask']['value']\n"
        "consume(mask)\n"
    )

    assert {link.object_ref.kind for link in resolved(text)} == {"cv_run"}


def test_unknown_calls_do_not_turn_registry_values_into_object_links():
    text = (
        "from cv_methods import CV_METHODS as methods\n"
        "unknown(methods)\n"
        "unknown(methods['run:r1'])\n"
        "result = unknown(methods['run:r1'])\n"
    )

    assert not resolved(text)


def test_unknown_registry_calls_and_method_calls_invalidate_later_uses():
    cases = (
        "from cv_methods import CV_METHODS as methods\nunknown(methods)\nmethods['run:r1'](image)\n",
        "from cv_methods import CV_METHODS as methods\nmethods.update({'run:r1': other})\nmethods['run:r1'](image)\n",
        "from cv_methods import CV_METHODS as methods\nmethods['run:r1'](unknown(methods))\n",
    )

    for text in cases:
        assert not resolved(text)


def test_unknown_result_method_call_invalidates_ports_but_output_sink_is_kept():
    stale = (
        "from cv_methods import CV_METHODS\n"
        "result = CV_METHODS['run:r1'](image)\n"
        "result.update({'ports': other})\n"
        "mask = result['ports']['mask']['value']\n"
        "consume(mask)\n"
    )
    output_sink = (
        "from cv_methods import CV_METHODS\n"
        "def run(image):\n"
        "    result = CV_METHODS['run:r1'](image)\n"
        "    mask = result['ports']['mask']['value']\n"
        "    consume(mask)\n"
        "    return mask\n"
    )

    assert {link.object_ref.kind for link in resolved(stale)} == {"cv_run"}
    links = resolved(output_sink)
    assert any(link.object_ref.kind == "cv_output" and link.anchor.range.start_line == 5 for link in links)
    assert any(link.object_ref.kind == "cv_output" and link.anchor.range.start_line == 6 for link in links)

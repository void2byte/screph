"""Finite tools for explicitly published editor documents."""
from ai_agent.contracts import ActionRiskLevel, ActionSpec
from screph_process.messages import QT_TRANSLATE_NOOP


def editor_document_specs():
    from PySide6.QtCore import QCoreApplication
    titles = {'list_documents': QT_TRANSLATE_NOOP(
        "EditorDocumentsAgentAdapter",
        "Открытые документы",
    ), 'read': QT_TRANSLATE_NOOP(
        "EditorDocumentsAgentAdapter",
        "Прочитать документ",
    ),
              'replace': QT_TRANSLATE_NOOP(
                  "EditorDocumentsAgentAdapter",
                  "Изменить текст документа",
              ), 'save': QT_TRANSLATE_NOOP(
                  "EditorDocumentsAgentAdapter",
                  "Сохранить документ",
              ),
              'operation_status': QT_TRANSLATE_NOOP(
                  "EditorDocumentsAgentAdapter",
                  "Состояние операции с документом",
              )}
    ref = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
    revision = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    definitions = (
        ('list_documents', {}, (), False),
        ('read', {'document_ref': ref, 'expected_revision': revision}, ('document_ref',), False),
        ('replace', {'document_ref': ref, 'expected_revision': revision,
                     'text': {'type': 'string', 'maxLength': 120000}},
         ('document_ref', 'expected_revision', 'text'), True),
        ('save', {'document_ref': ref, 'expected_revision': revision}, ('document_ref', 'expected_revision'), True),
        ('operation_status', {'operation_ref': ref}, ('operation_ref',), False),
    )
    return tuple(ActionSpec(kind='editor.' + name, competence='application', adapter_key='editor_documents',
                            title=QCoreApplication.translate('EditorDocumentsAgentAdapter', titles[name]), summary='Use an explicitly registered text owner. References grant no filesystem or execution access.',
                            risk_level=ActionRiskLevel.MEDIUM if mutation else ActionRiskLevel.READ_ONLY,
                            permission_required=mutation, required_input_keys=required,
                            input_schema={'type': 'object', 'additionalProperties': False,
                                          'properties': properties, 'required': list(required)})
                 for name, properties, required, mutation in definitions)

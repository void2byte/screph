"""Prove identical recorded recipe bytes after replacing only a fresh import identity."""
from pathlib import Path


def prove_import_identity(recording_root, original, current):
    from application_test_lab.recorded_agent_demo.contracts import load_recording
    from .agent_recordings.annotation_contract import verify_inputs
    from .agent_recordings.inputs import bounded_json
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from project_core import resolve_artifact_ref

    # The companion is the integrity-checked CV recording of the same input.
    directory = Path(recording_root).parents[1] / 'native-agent-cv-evidence/recording'
    reply = load_recording('film-parts-cv', root=directory)
    verify_inputs(list(reply.inputs), directory)
    row, = [item for item in reply.inputs if item['kind'] == 'cv_context']
    source, _ = bounded_json(directory / row['file'], limit=64000)
    if (source['source_sha256'] != original['source_sha256']
            or source['source_size'] != original['source_size'] or source['roi'] != original['roi']):
        raise ValueError('Original CV companion belongs to a different input or ROI')
    path = Path(current['project_path']).resolve(strict=True)
    package = ProjectPackageReader().read(str(path))
    if not package.ok or package.canonical_content_sha256 != current['project_sha256']:
        raise ValueError('Current recipe requires its verified canonical project')
    artifacts = resolve_artifact_ref(path.parent, package.artifact_root_rel, require_exists=True)
    candidates = list(artifacts.rglob('config_snapshot.json'))
    if len(candidates) > 64:
        raise ValueError('Too many recipe snapshots in the film project')
    matches = []
    for candidate in candidates:
        document, _ = bounded_json(candidate, limit=1_000_000)
        if document.get('execution_recipe_hash') == current['recipe_sha256']:
            matches.append(document)
    if len(matches) != 1:
        raise ValueError('Current recipe snapshot is missing or ambiguous')
    graph = CVExecutionRecipeGraph.from_dict(matches[0]['execution_recipe_graph'])
    if graph.recipe_hash != current['recipe_sha256'] or len(graph.inputs) != 1:
        raise ValueError('Current recipe differs from its native publication')
    if (graph.inputs[0].source != 'canonical_source'
            or graph.inputs[0].source_ref != graph.lineage.canonical_source_ref):
        raise ValueError('Only a canonical source import identity may be projected')
    comparison = graph.canonical_dict()
    comparison['inputs'][0]['source_ref'] = source['source_ref']
    comparison['lineage']['canonical_source_ref'] = source['source_ref']
    from application_test_lab.recorded_agent_demo.recipe_projection import verify_archive_hash
    admission_projection = verify_archive_hash(comparison, original['recipe_sha256'])
    return dict(proof='full_canonical_recipe_hash_after_source_identity_reconstruction',
                current_recipe_sha256=current['recipe_sha256'],
                original_recipe_sha256=original['recipe_sha256'],
                current_source_ref=graph.inputs[0].source_ref, original_source_ref=source['source_ref'],
                admission_projection=admission_projection,
                native_project_modified=False, original_recording_modified=False)

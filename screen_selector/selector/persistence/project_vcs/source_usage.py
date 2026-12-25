"""Merge the source image membership recorded by each branch's Save."""

from .three_way import merge_keyed, merge_ordered_set


def merged_source_element_ids(base, ours, theirs, elements):
    """Project each branch's local element IDs through UUID into the result namespace."""
    final_ids = {row['uuid_val']: row['id'] for row in elements}

    def usage(document):
        local_ids = {row['id']: final_ids.get(row['uuid_val']) for row in document.get('gui_elements', ())}
        rows = {}
        for source in document.get('source_images', ()):
            recorded = source.get('used_by', {}).get('element_ids', ())
            # Old snapshots can mention IDs predating the available elements. Preserve
            # that opaque history. A known UUID deleted from the result is different.
            ids = [local_ids.get(ref, ref) for ref in recorded]
            rows[source['id']] = [ref for ref in ids if ref is not None]
        return rows

    original, left, right = map(usage, (base, ours, theirs))
    result = {}
    for source_id in left.keys() | right.keys():
        if source_id in left and source_id in right:
            result[source_id] = merge_ordered_set(original.get(source_id, []), left[source_id], right[source_id])
        else:
            # If a changed/deleted source is explicitly retained, keep the surviving
            # branch's complete membership. The collection merge decides its presence.
            result[source_id] = left.get(source_id, right.get(source_id))
    return result


def with_source_element_ids(sources, memberships):
    """Replace only the typed element list; reference and provenance fields stay owned by the source."""
    result = []
    for source in sources:
        ids = memberships.get(source['id'])
        usage = source.get('used_by', {})
        if ids is None or list(usage.get('element_ids', ())) == ids:
            result.append(source)
            continue
        usage = dict(usage)
        if ids:
            usage['element_ids'] = ids
        else:
            usage.pop('element_ids', None)
        result.append(dict(source, used_by=usage))
    return result


def merge_source_images(base, ours, theirs, elements, conflicts, resolutions):
    memberships = merged_source_element_ids(base, ours, theirs, elements)
    sources = [doc.get('source_images', []) for doc in (base, ours, theirs)]
    before = {src['id']: src for src in sources[1]}
    shared = before.keys() & {src['id'] for src in sources[2]}
    # The source choice resolves source metadata. Membership for a shared
    # source belongs to the surviving elements, including those from both sides.
    shared_memberships = {key: memberships[key] for key in shared}
    projected = [with_source_element_ids(rows, shared_memberships) for rows in sources]
    merged = merge_keyed(*projected, key=lambda source: source['id'],
                         label=lambda source: f"source_image {source['id']}",
                         conflicts=conflicts, resolutions=resolutions)
    merged.items = with_source_element_ids(merged.items, memberships)
    for source in merged.items:
        key = source['id']
        if key in before and key not in merged.changed and source != before[key]:
            merged.changed.append(key)
    return merged

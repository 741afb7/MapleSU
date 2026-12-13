"""Select compiler-proof requirements from consumed configuration fields.

A group in ``configProfiles`` describes one consumed configuration matrix. It
applies to every kernel family whose compatibility contract consumes its full
``requiresConsumed`` field set unless the group limits itself with an explicit
``kernelSeries`` list. Series scope is an author declaration, not a runtime
guess: device names, build IDs and release strings never select a proof.
"""


def _series_scope(group):
    scope = group.get('kernelSeries')
    if scope is None:
        return None
    if (not isinstance(scope, list) or not scope
            or any(not isinstance(item, str) or not item for item in scope)
            or len(set(scope)) != len(scope)):
        raise ValueError('Invalid config profile kernel series scope')
    return scope


def required_profiles(policy, contract):
    if policy.get('schemaVersion') != 1:
        raise ValueError('Unknown config profile policy')
    values = contract['config']
    series = contract.get('kernelSeries')
    declarations = [(profile, False) for profile in
                    policy.get('profilesBySeries', {}).get(series, [])]
    # A group describes one consumed configuration matrix. Requiring its full
    # field set avoids projecting a proof recipe onto unrelated header features.
    # Version, build ID and device identity do not select these requirements;
    # only an explicit group-level kernelSeries list narrows them.
    for group in policy.get('configProfiles', []):
        required = group['requiresConsumed']
        if not required or len(set(required)) != len(required):
            raise ValueError('Invalid config profile requirements')
        scope = _series_scope(group)
        if scope is not None and series not in scope:
            continue
        entries = [(profile, False) for profile in group.get('equivalentConfigs', [])]
        entries += [(profile, True) for profile in group.get('payloadVariants', [])]
        if any(not profile or not set(profile) <= set(required) for profile, _ in entries):
            raise ValueError('Config profile overrides undeclared fields')
        if set(required) <= values.keys():
            declarations.extend(entries)
    result = []
    for profile, payload_variant in declarations:
        variant = {key: value for key, value in profile.items() if key in values and values[key] != value}
        requirement = (variant, payload_variant)
        if variant and requirement not in result:
            result.append(requirement)
    return result


def declared_profiles(policy, contract):
    # Return the group declarations that apply to this contract, unprojected.
    # required_profiles() answers "which proof is still missing" by projecting a
    # declaration onto the observed config. Once a proof is folded back into the
    # contract that projection collapses to an empty difference, so completeness
    # has to be judged against the declarations themselves.
    if policy.get('schemaVersion') != 1:
        raise ValueError('Unknown config profile policy')
    values = contract['config']
    series = contract.get('kernelSeries')
    result = []
    for profile in policy.get('profilesBySeries', {}).get(series, []):
        result.append(({key: value for key, value in profile.items() if key in values}, False))
    for group in policy.get('configProfiles', []):
        required = group['requiresConsumed']
        scope = _series_scope(group)
        if scope is not None and series not in scope:
            continue
        if not set(required) <= values.keys():
            continue
        result.extend((profile, False) for profile in group.get('equivalentConfigs', []))
        result.extend((profile, True) for profile in group.get('payloadVariants', []))
    return [item for item in result if item[0]]

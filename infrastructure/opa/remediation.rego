# Change policy for agent-proposed actions. Mirrors backend/app/remediation/policy.py:evaluate_option;
# tests/test_remediation.py checks that both give the same decision for the same inputs.
package nexus.remediation

import rego.v1

default non_changing := false

non_changing if input.option.action in input.non_changing

executable if input.option.action in input.executable

target_permitted if input.option.target in input.allowed_targets[input.option.action]

violations contains sprintf("Action '%s' is not on the allowed list", [input.option.action]) if {
	not non_changing
	not executable
}

violations contains sprintf("'%v' is not a permitted target for %s", [object.get(input.option, "target", null), input.option.action]) if {
	not non_changing
	input.allowed_targets[input.option.action]
	not target_permitted
}

violations contains "Code changes need a patch that passed the sandbox" if {
	input.option.action == "apply_code_patch"
	not patch_tested
}

patch_tested if {
	input.option.parameters.tested == true
	input.option.parameters.plan_id != ""
	input.option.parameters.fingerprint != ""
}

violations contains "High-risk changes are never executed by agents" if {
	not non_changing
	input.option.risk == "high"
}

violations contains "Actions run only against the connected local simulator" if {
	not non_changing
	input.simulator_connected != true
}

checks := ["Action changes nothing; no approval needed"] if non_changing

checks := ["Evaluated by OPA against the remediation policy", "A human approval is required before execution"] if not non_changing

decision := {
	"allowed": count(violations) == 0,
	"requires_approval": requires_approval,
	"checks": checks,
	"violations": sort(violations),
}

default requires_approval := true

requires_approval := false if non_changing

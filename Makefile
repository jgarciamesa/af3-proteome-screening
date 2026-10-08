# Resolve cleanup paths relative to this Makefile, including with make -f.
PROJECT_ROOT := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))

.PHONY: help clean
.DEFAULT_GOAL := help

help:
	@echo "make clean    Remove all split-workflow run outputs and Nextflow state."
	@echo "make -n clean Preview the cleanup commands without deleting files."

# Run only after jobs finish. This also deletes precomputed data and resume state.
# Preserve source FASTA/JSON inputs, containers, models, and workflow code/tools.
clean:
	cd "$(PROJECT_ROOT)" && rm -rf -- \
		work work_split_* \
		results summaries logs \
		workflow/input_jsons workflow/manifests \
		.nextflow .nextflow.log*

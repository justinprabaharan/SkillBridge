# Evaluation plan

The foundation tests normalization, chunk metadata, invalid chunk configuration, resource limits, owner/document scope, and document-type retrieval filtering. A complete V1 evaluation dataset still needs synthetic or owner-approved cases covering skill extraction precision/recall, required/preferred classification, full/partial/missing evidence, duplicate and synonymous skills, invalid or malformed provider output, missing evidence, unsupported claims, prompt injection, score consistency, and incomplete documents.

Do not report retrieval, evidence coverage, unsupported-claim, validity, latency, or token metrics until the evaluation has actually run. Record dataset provenance, provider/model, configuration, and limitations with each run.

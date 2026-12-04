// The existing Ollama cloud route reports its underlying model without '-cloud'.
// Accept this one documented alias; preserve every authentic response byte/name.
export function summarizeProviderStream(raw, requestedModel) {
  const chunks = raw.toString('utf8').trim().split(/\r?\n/).filter(Boolean).map(line=>JSON.parse(line));
  const allowed = new Set([requestedModel]);
  if (requestedModel === 'deepseek-v4.1-flash:1017-cloud') allowed.add('deepseek-v4.1-flash:1017');
  const actualModels = [...new Set(chunks.filter(c=>c.model).map(c=>c.model))];
  if (actualModels.some(model=>!allowed.has(model))) throw new Error('Actual model identity differs from the requested route and its exact known alias');
  const final = chunks.findLast(c=>c.done);
  return {chunks,final,actual_model:final?.model || actualModels[0] || null,actual_models:actualModels};
}

type EngineModels = { id: string; models: 'default' | 'provider'; via?: string[] }

/** Is `model` one that `engine` runs? The rules of the server (engines.model_fits): a model it does not run is dropped
 *  with the change of engine, and its default answers. Engine not known yet: nothing is ruled out. */
export function runsModel(engine: EngineModels | null | undefined, model: string): boolean {
  if (!engine || !model) return true
  const provider = /^[\w.-]+(?=\/)/.exec(model)?.[0]
  if (engine.models === 'provider') return !!provider
  if (provider) return !!engine.via?.includes(provider)
  return engine.id === 'claude-code' || !isClaudeId(model)
}

function isClaudeId(model: string): boolean {
  const m = model.trim().toLowerCase()
  return m.startsWith('claude') || ['haiku', 'sonnet', 'opus', 'fable', 'best', 'default', 'opusplan'].includes(m.split('[')[0])
}

/** The model a session keeps when its next turns go from an engine to another, as the server decides it
 *  (service.update_session): a bare id belongs to the engine it was chosen for, except a Claude one going to Claude Code. */
export function modelAfterSwitch(model: string, was: string, to: EngineModels | null | undefined): string {
  if (!to || was === to.id) return model
  const bare = !model.includes('/') && !(to.id === 'claude-code' && isClaudeId(model))
  return bare || !runsModel(to, model) ? '' : model
}

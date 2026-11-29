export const DEFAULT_AGENT_NAME = 'AgentOS-Next'
export const LEGACY_AGENT_NAME = 'Agent'

export function resolveAgentName(value?: string | null): string {
  const trimmed = (value ?? '').trim()
  return !trimmed || trimmed === LEGACY_AGENT_NAME || trimmed === 'Monaw' ? DEFAULT_AGENT_NAME : trimmed
}

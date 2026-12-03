/** Dependency-free adapters for JARVIS shared contract v1.
 * Export helpers only: application policy and credential storage stay local.
 */
import { randomUUID } from 'node:crypto';

export const CONTRACT_VERSION = '1.0';
const SOURCE_APPS = new Set(['mark-lviii', 'jarvis-tauri']);
const CAPABILITIES = new Set(['text', 'vision', 'audio_in', 'audio_out', 'tool_calling', 'streaming']);
const SAFE_PREFERENCES = new Set([
  'local_only', 'morning_brief_enabled', 'wake_word_enabled',
  'hud_style', 'approval_policy', 'push_to_talk_enabled',
]);
const TASK_STATES = new Set([
  'accepted', 'queued', 'running', 'review', 'waiting_approval', 'paused',
  'blocked', 'succeeded', 'failed', 'cancelled',
]);

function assertSource(sourceApp) {
  if (!SOURCE_APPS.has(sourceApp)) throw new TypeError('unknown JARVIS source app');
}

export function providerRef(provider, model, capabilities = []) {
  provider = String(provider ?? '').trim();
  model = String(model ?? '').trim();
  const caps = [...new Set(capabilities)].sort();
  if (!provider || provider.length > 80 || !model || model.length > 160) {
    throw new TypeError('provider and model must be non-empty and within contract limits');
  }
  if (caps.some((value) => !CAPABILITIES.has(value))) throw new TypeError('unsupported provider capability');
  return { provider, model, capabilities: caps };
}

export function taskEvent(sourceApp, taskId, state, { title, message, occurredAt = new Date().toISOString() } = {}) {
  assertSource(sourceApp);
  taskId = String(taskId ?? '').trim();
  if (!taskId || taskId.length > 160) throw new TypeError('task id must be non-empty and within contract limits');
  if (!TASK_STATES.has(state)) throw new TypeError('unknown shared task state');
  return {
    contractVersion: CONTRACT_VERSION,
    eventId: randomUUID(), occurredAt, sourceApp, taskId, state,
    ...(title === undefined ? {} : { title: String(title).slice(0, 500) }),
    ...(message === undefined ? {} : { message: String(message).slice(0, 2000) }),
  };
}

export function settingsExport(sourceApp, settings, {
  providers = [], enabledCapabilities = [], exportedAt = new Date().toISOString(),
} = {}) {
  assertSource(sourceApp);
  if (!settings || typeof settings !== 'object' || Array.isArray(settings)) {
    throw new TypeError('settings must be an object');
  }
  const preferences = Object.fromEntries(
    Object.entries(settings).filter(([key]) => SAFE_PREFERENCES.has(key)),
  );
  const enabled = [...new Set(enabledCapabilities)].sort();
  if (enabled.some((value) => typeof value !== 'string' || !/^[a-z][a-z0-9_.-]{1,63}$/.test(value))) {
    throw new TypeError('invalid capability id');
  }
  return {
    contractVersion: CONTRACT_VERSION, sourceApp, exportedAt, preferences,
    providers: providers.map(({ provider, model, capabilities = [] }) => providerRef(provider, model, capabilities)),
    enabledCapabilities: enabled,
  };
}

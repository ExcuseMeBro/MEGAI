// node --test review-auto.test.mjs  (Node strips the TypeScript types of review.ts)
// Factory's own reviewer selection for review.model "auto": the other family than the writer.
import assert from 'node:assert/strict';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { reviewConfig, reviewerModel } from './review.ts';

async function configWith(review) {
  const dir = mkdtempSync(join(tmpdir(), 'factory-review-'));
  writeFileSync(join(dir, 'factory.json'), JSON.stringify({ review }));
  return reviewConfig(dir, {});
}

test('factory.json accepts "auto" and rejects other non-model values', async () => {
  assert.equal((await configWith({ model: 'auto' })).model, 'auto');
  await assert.rejects(configWith({ model: 'gpt' }), /review\.model must be "auto", provider\/id/);
});

test('"auto" reviews with the other model family than the writer', async () => {
  const config = await configWith({ model: 'auto' });
  assert.equal(reviewerModel(config, { provider: 'opencode-go', id: 'deepseek-v4.1-flash', thinking: 'high' }), 'openai-codex/gpt-6.2-sol:medium');
  assert.equal(reviewerModel(config, { provider: 'openai-codex', id: 'gpt-6.2-sol', thinking: 'high' }), 'opencode-go/deepseek-v4.1-flash:high');
  assert.equal(reviewerModel(config, { provider: 'openai', id: 'gpt-5.3-codex', thinking: 'medium' }), 'opencode-go/deepseek-v4.1-flash:high');
  assert.equal(reviewerModel(config, { provider: 'openrouter', id: 'openai/gpt-6.2-sol', thinking: 'high' }), 'opencode-go/deepseek-v4.1-flash:high', 'GPT through another provider');
  assert.equal(reviewerModel(config, { provider: 'deepseek', id: 'deepseek-flash', thinking: 'high' }), 'openai-codex/gpt-6.2-sol:medium');
  assert.equal(reviewerModel(config, { provider: 'antigravity', id: 'gemini-4-hydrogen', thinking: 'high' }), 'openai-codex/gpt-6.2-sol:medium');
});

test('without a model the writer reviews in a fresh context; an explicit model wins', async () => {
  assert.equal(reviewerModel(await configWith({}), { provider: 'opencode-go', id: 'deepseek-v4.1-flash', thinking: 'high' }), 'opencode-go/deepseek-v4.1-flash:high');
  assert.equal(reviewerModel(await configWith({ model: 'openai-codex/gpt-6.1-terra:low' }), { provider: 'opencode-go', id: 'x', thinking: 'high' }), 'openai-codex/gpt-6.1-terra:low');
});

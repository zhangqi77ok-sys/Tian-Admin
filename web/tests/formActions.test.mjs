import test from 'node:test';
import assert from 'node:assert/strict';
import {
  applyResponseMappings,
  buildActionBody,
  getByPath,
  interpolateTemplate,
  isSafeInternalApiUrl,
} from '../src/lib/formActions.ts';

test('getByPath extracts nested object & array values and blocks prototype keys', () => {
  const data = { data: { items: [{ name: 'Sensor-A', temp: 42.5 }] } };
  assert.equal(getByPath(data, 'data.items.0.name'), 'Sensor-A');
  assert.equal(getByPath(data, 'data.items.0.temp'), 42.5);
  assert.equal(getByPath(data, 'data.items.5.name'), undefined);
  assert.equal(getByPath(data, '__proto__.polluted'), undefined);
});

test('interpolateTemplate resolves form, tenant, and user variables with optional URL encoding', () => {
  const ctx = {
    form: { dept_id: 'd 01', amount: 500 },
    tenant: { id: 't_1' },
    user: { id: 'u_9', username: 'alice' },
  };
  assert.equal(
    interpolateTemplate('/iam-api/api/v1/users?dept={{form.dept_id}}&t={{tenant.id}}', ctx, { encodeUrl: true }),
    '/iam-api/api/v1/users?dept=d%2001&t=t_1'
  );
  const body = buildActionBody('{"amount": {{form.amount}}, "actor": "{{user.username}}"}', ctx);
  assert.deepEqual(body, { amount: 500, actor: 'alice' });
});

test('applyResponseMappings maps response JSON paths to form target fields', () => {
  const resp = { device: { location: 'Plant-A', status: 'ONLINE' } };
  const patch = applyResponseMappings(resp, [
    { sourcePath: 'device.location', targetFieldKey: 'install_loc' },
    { sourcePath: 'device.status', targetFieldKey: 'dev_status' },
    { sourcePath: 'device.missing', targetFieldKey: 'ignored' },
  ]);
  assert.deepEqual(patch, { install_loc: 'Plant-A', dev_status: 'ONLINE' });
});

test('isSafeInternalApiUrl allows internal gateway prefixes and blocks external/SSRF URLs', () => {
  assert.equal(isSafeInternalApiUrl('/iam-api/api/v1/users'), true);
  assert.equal(isSafeInternalApiUrl('/iot-api/api/v1/iot/devices'), true);
  assert.equal(isSafeInternalApiUrl('/ai-api/api/v1/ai/completions'), true);
  assert.equal(isSafeInternalApiUrl('http://169.254.169.254/latest/meta-data'), false);
  assert.equal(isSafeInternalApiUrl('//evil.com/steal'), false);
  assert.equal(isSafeInternalApiUrl('/iam-api/../etc/passwd'), false);
  // 独立 form/workflow 服务已冻结待删（ADR 0001 阶段 B），v2 前缀不再放行
  assert.equal(isSafeInternalApiUrl('/form-v2-api/api/v1/forms/definitions'), false);
  assert.equal(isSafeInternalApiUrl('/workflow-v2-api/api/v1/workflows/tasks/todo'), false);
});

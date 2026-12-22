import assert from 'node:assert/strict';
import test from 'node:test';

import {
  normalizeTslSchema,
  parseTslSchemaJson,
  serializeTslSchema,
} from '../src/lib/tsl.ts';

test('parse full TSL with enum, struct and parameter lists', () => {
  const schema = parseTslSchemaJson(JSON.stringify({
    properties: [
      {
        code: 'mode',
        name: '工作模式',
        data_type: 'enum',
        access: 'rw',
        enum_specs: [
          { value: '0', name: '自动' },
          { value: '1', name: '手动' },
        ],
      },
      {
        code: 'position',
        name: '位置',
        data_type: 'struct',
        fields: [
          { code: 'longitude', name: '经度', data_type: 'float', unit: '°' },
          {
            code: 'source',
            name: '来源',
            data_type: 'enum',
            enum_specs: [{ value: 'gps', name: 'GPS' }],
          },
        ],
      },
    ],
    events: [
      {
        code: 'position_report',
        name: '位置上报',
        level: 'INFO',
        output_params: [{ code: 'position', name: '位置', data_type: 'string' }],
      },
    ],
    services: [
      {
        code: 'set_interval',
        name: '设置周期',
        call_type: 'sync',
        input_params: [{ code: 'interval', name: '周期', data_type: 'int', min: 1 }],
        output_params: [{ code: 'accepted', name: '是否接受', data_type: 'bool' }],
      },
    ],
  }));

  assert.deepEqual(schema.properties[0].enum_specs, [
    { value: '0', name: '自动' },
    { value: '1', name: '手动' },
  ]);
  assert.equal(schema.properties[1].fields[1].enum_specs[0].name, 'GPS');
  assert.equal(schema.events[0].output_params[0].code, 'position');
  assert.equal(schema.services[0].input_params[0].min, 1);
  assert.equal(schema.services[0].output_params[0].data_type, 'bool');
});

test('missing optional arrays default to empty lists', () => {
  assert.deepEqual(normalizeTslSchema({ properties: [] }), {
    properties: [],
    events: [],
    services: [],
  });
});

test('reject invalid top-level structure', () => {
  assert.throws(() => normalizeTslSchema(null), /TSL 必须是 JSON 对象/);
  assert.throws(() => normalizeTslSchema([]), /TSL 必须是 JSON 对象/);
  assert.throws(() => normalizeTslSchema({ properties: {} }), /properties 必须是数组/);
  assert.throws(() => normalizeTslSchema({ events: {} }), /events 必须是数组/);
  assert.throws(() => normalizeTslSchema({ services: {} }), /services 必须是数组/);
});

test('reject invalid property definitions with their paths', () => {
  assert.throws(
    () => normalizeTslSchema({ properties: [{ name: '温度', data_type: 'float' }] }),
    /properties\[0\]\.code 不能为空/,
  );
  assert.throws(
    () => normalizeTslSchema({ properties: [{ code: 'temperature', data_type: 'float' }] }),
    /properties\[0\]\.name 不能为空/,
  );
  assert.throws(
    () => normalizeTslSchema({ properties: [{ code: 'temperature', name: '温度', data_type: 'date' }] }),
    /properties\[0\]\.data_type 不支持/,
  );
});

test('reject malformed enum specs and struct fields', () => {
  assert.throws(
    () => normalizeTslSchema({
      properties: [{
        code: 'mode',
        name: '模式',
        data_type: 'enum',
        enum_specs: [{ value: '0' }],
      }],
    }),
    /properties\[0\]\.enum_specs\[0\]\.name 不能为空/,
  );
  assert.throws(
    () => normalizeTslSchema({
      properties: [{
        code: 'position',
        name: '位置',
        data_type: 'struct',
        fields: [{ code: 'longitude', name: '经度' }],
      }],
    }),
    /properties\[0\]\.fields\[0\]\.data_type 不能为空/,
  );
});

test('validate event and service parameter lists', () => {
  assert.throws(
    () => normalizeTslSchema({
      events: [{ code: 'alarm', name: '告警', output_params: [{ code: 'value', name: '值', data_type: 'float' }] }],
      services: [{ code: 'set_interval', name: '设置周期', input_params: {} }],
    }),
    /services\[0\]\.input_params 必须是数组/,
  );
});

test('blank optional rows are ignored but partial rows are rejected', () => {
  const schema = normalizeTslSchema({
    properties: [{ code: '', name: '', data_type: 'float' }],
    events: [{
      code: 'alarm',
      name: '告警',
      output_params: [{ code: '', name: '', data_type: 'string' }],
    }],
  });
  assert.deepEqual(schema.properties, []);
  assert.deepEqual(schema.events[0].output_params, []);

  assert.throws(
    () => normalizeTslSchema({ properties: [{ code: 'temperature', name: '', data_type: 'float' }] }),
    /properties\[0\]\.name 不能为空/,
  );
});

test('serialized JSON can be imported again', () => {
  const source = {
    properties: [{ code: 'temperature', name: '温度', data_type: 'float', min: -20, max: 40 }],
    events: [],
    services: [],
  };
  const serialized = serializeTslSchema(source);
  assert.deepEqual(parseTslSchemaJson(serialized), source);
});

test('malformed JSON reports a readable error', () => {
  assert.throws(() => parseTslSchemaJson('{bad json'), /TSL JSON 格式错误/);
});
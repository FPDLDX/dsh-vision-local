/**
 * define-tool.js — 自己实现的 defineTool 兜底（不依赖 @deepseek-ai/dsh-tools）。
 *
 * DSH 宿主把 @deepseek-ai/dsh-tools 打进 app.asar，从 profile 的 node_modules
 * 解析不到它。插件加载时先试 `import('@deepseek-ai/dsh-tools')`，失败就用这里这份：
 *
 * author 风格的 spec：parameters 是「属性名 → schema」的对象映射，
 * `required: true` 写在属性里（不是 JSON Schema 的 required 数组）。
 * 编译后交给宿主 tools.register() 的是标准 JSON Schema 形状。
 */

function isObj(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

const PASS_KEYS = [
  'title', 'description', 'enum', 'const', 'default', 'examples',
  'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
  'minLength', 'maxLength', 'pattern', 'format',
  'minItems', 'maxItems', 'uniqueItems', 'nullable',
];

function compile(spec, where) {
  if (!isObj(spec)) throw new Error(`${where} 必须是 schema 对象`);
  if (spec.type === 'json') {
    const out = {};
    if (typeof spec.description === 'string') out.description = spec.description;
    return out;
  }
  const out = {};
  if (spec.type !== undefined) {
    if (typeof spec.type === 'string') out.type = spec.type;
    else if (Array.isArray(spec.type)) out.type = spec.type.map(String);
    else throw new Error(`${where}.type 必须是字符串或字符串数组`);
  }
  for (const key of PASS_KEYS) {
    if (spec[key] !== undefined) out[key] = spec[key];
  }
  if (spec.additionalProperties !== undefined) {
    out.additionalProperties = isObj(spec.additionalProperties)
      ? compile(spec.additionalProperties, `${where}.additionalProperties`)
      : spec.additionalProperties;
  }
  if (spec.items !== undefined) out.items = compile(spec.items, `${where}.items`);
  if (spec.properties !== undefined) {
    const sub = propertyMapToSchema(spec.properties);
    out.properties = sub.properties;
    if (sub.required) out.required = sub.required;
  }
  if (Array.isArray(spec.required)) out.required = [...spec.required];
  return out;
}

/** 属性映射 → { properties, required[] }；属性上的 `required: true` 会被提到父级。 */
function propertyMapToSchema(map) {
  if (!isObj(map)) throw new Error('parameters 必须是对象');
  const properties = {};
  const required = [];
  for (const [name, prop] of Object.entries(map)) {
    if (!isObj(prop)) throw new Error(`parameters.${name} 必须是 schema 对象`);
    const { required: isRequired, ...rest } = prop;
    properties[name] = compile(rest, `parameters.${name}`);
    if (isRequired === true) required.push(name);
  }
  return required.length ? { properties, required } : { properties };
}

export function parametersToJsonSchema(spec = {}) {
  const { properties, required } = propertyMapToSchema(spec ?? {});
  return { type: 'object', properties, ...(required ? { required } : {}) };
}

export function outputSchemaToJsonSchema(spec = {}) {
  return compile(spec ?? {}, 'schema');
}

/**
 * 与宿主 defineTool 相同签名/返回值形状的兜底（不做运行时参数校验）。
 * @param {object} options
 * @returns {object} registry-ready tool definition
 */
export function defineToolCompat(options) {
  if (!isObj(options)) throw new Error('defineTool: options 必须是对象');
  const { name, description, parameters, output, execute } = options;
  if (typeof name !== 'string' || !name) throw new Error('defineTool: name 必须是非空字符串');
  if (typeof execute !== 'function') throw new Error(`defineTool(${name}): execute 必须是函数`);
  if (!isObj(output)) throw new Error(`defineTool(${name}): 缺 output`);
  if (typeof output.render !== 'function') throw new Error(`defineTool(${name}): output.render 必须是函数`);
  if (options.timeoutMs !== undefined
    && (!Number.isFinite(options.timeoutMs) || options.timeoutMs <= 0)) {
    throw new Error(`defineTool(${name}): timeoutMs 必须是正数`);
  }

  const tool = {
    name,
    description: typeof description === 'string' ? description : '',
    parameters: parametersToJsonSchema(parameters ?? {}),
    output: {
      schema: outputSchemaToJsonSchema(output.schema ?? {}),
      render: output.render,
      ...(typeof output.presentationMeta === 'function'
        ? { presentationMeta: output.presentationMeta }
        : {}),
    },
    async execute(args, exec) {
      return execute(args, exec);
    },
  };
  if (options.deferLoading === true) tool.deferLoading = true;
  if (options.timeoutMs !== undefined) tool.timeoutMs = options.timeoutMs;
  for (const key of ['projectContent', 'finalizeContent', 'presentCall', 'presentResult', 'isConcurrencySafe']) {
    if (typeof options[key] === 'function') tool[key] = options[key];
  }
  return tool;
}

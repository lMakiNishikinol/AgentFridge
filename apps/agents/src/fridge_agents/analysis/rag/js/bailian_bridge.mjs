// 仅在子进程内复用官方 CLI 的凭据解析。认证值不会通过 stdout 返回 Python。
import { pathToFileURL } from 'node:url';
import { resolve, relative, isAbsolute, sep, dirname, basename } from 'node:path';
import { realpathSync, existsSync } from 'node:fs';

function fail(code, message) {
  process.stdout.write(JSON.stringify({error: {code, message}}));
  process.exitCode = 1;
}

try {
  let input = '';
  process.stdin.setEncoding('utf8');
  for await (const part of process.stdin) {
    input += part;
    if (input.length > 200000) throw new Error('INPUT_TOO_LARGE');
  }
  const request = JSON.parse(input);
  const root = realpathSync(request.workspace);
  const inside = path => {
    const actual = existsSync(path) ? realpathSync(path) : resolve(realpathSync(dirname(path)), basename(path));
    const rel = relative(root, actual);
    return rel !== '..' && !rel.startsWith('..' + sep) && !isAbsolute(rel);
  };
  const modulePath = resolve(root, '.tools/bailian/npm/node_modules/bailian-cli/node_modules/bailian-cli-core/dist/index.mjs');
  if (!inside(modulePath)) throw new Error('CONFIG_OUTSIDE_WORKSPACE');
  const core = await import(pathToFileURL(modulePath));
  if (![core.getConfigPath(), core.getCredentialsPath()].every(inside)) throw new Error('CONFIG_OUTSIDE_WORKSPACE');
  const auth = core.resolveApiKey(core.buildSources({}));
  const base = new URL(auth.baseUrl);
  // 不将现有凭据发送到任意代理或其他地域；保留账号原有业务空间。
  if (base.protocol !== 'https:' || base.username || base.password
      || !(/^[a-z0-9-]+\.cn-beijing\.maas\.aliyuncs\.com$/i.test(base.hostname)
           || base.hostname === 'dashscope.aliyuncs.com')) throw new Error('ENDPOINT_UNSUPPORTED');
  if (request.action === 'inspect') {
    process.stdout.write(JSON.stringify({authenticated: Boolean(auth.token), endpoint: base.origin, credential_source: auth.source}));
  } else {
    if (request.expected_endpoint && request.expected_endpoint !== base.origin) throw new Error('CONNECTION_CHANGED');
    let endpoint, body;
    if (request.action === 'embed') {
      if (request.model !== 'qwen3.7-text-embedding-flash' || request.dimensions !== 1024
          || !Array.isArray(request.texts) || request.texts.length < 1 || request.texts.length > 20
          || request.texts.some(t => typeof t !== 'string' || !t.trim() || t.length > 8000)
          || !['document', 'query'].includes(request.text_type)) throw new Error('INVALID_REQUEST');
      endpoint = new URL('/api/v1/services/embeddings/text-embedding/text-embedding', base);
      const parameters = {dimension: request.dimensions, text_type: request.text_type};
      if (request.text_type === 'query' && request.instruct) parameters.instruct = request.instruct;
      body = {model: request.model, input: {texts: request.texts}, parameters};
    } else if (request.action === 'chat') {
      if (request.model !== 'qwen3.8-flash' || !Array.isArray(request.messages)) throw new Error('INVALID_REQUEST');
      endpoint = new URL('/compatible-mode/v1/chat/completions', base);
      body = {model: request.model, messages: request.messages, stream: false, temperature: 0.1, max_tokens: 1500};
    } else throw new Error('INVALID_REQUEST');
    const response = await fetch(endpoint, {
      method: 'POST', redirect: 'error',
      headers: {'Authorization': `Bearer ${auth.token}`, 'Content-Type': 'application/json'},
      body: JSON.stringify(body), signal: AbortSignal.timeout(120000),
    });
    if (!response.ok) {
      const codes = {400: ['INVALID_MODEL_REQUEST', '模型参数不受支持或请求无效'],
                     401: ['AUTH_FAILED', '现有百炼认证无效或已过期'],
                     403: ['ACCESS_DENIED', '账号无权调用该模型'],
                     404: ['MODEL_NOT_AVAILABLE', '当前业务空间或地域没有该模型接口'],
                     429: ['RATE_LIMITED', '调用限流或账号配额不足']};
      const [code, message] = codes[response.status] || ['MODEL_HTTP_ERROR', `模型接口返回 HTTP ${response.status}`];
      fail(code, message);
    } else {
      // 不输出响应头、请求头、配置或第三方错误原文。
      const data = await response.json();
      if (data.code || data.error) fail('MODEL_API_ERROR', '模型接口返回错误对象');
      else process.stdout.write(JSON.stringify(data));
    }
  }
} catch (error) {
  const known = {ENDPOINT_UNSUPPORTED: '首版仅支持现有北京业务空间或官方北京域名',
                 CONNECTION_CHANGED: 'CLI 业务空间在本次运行中发生变化，请重新初始化查询组件',
                 CONFIG_OUTSIDE_WORKSPACE: 'CLI 配置或模块不在项目目录内',
                 INVALID_REQUEST: '适配器请求参数无效', INPUT_TOO_LARGE: '适配器输入过大'};
  if (known[error.message]) fail(error.message, known[error.message]);
  else if (['TimeoutError', 'AbortError'].includes(error.name)) fail('MODEL_TIMEOUT', '模型接口调用超时');
  else fail('BAILIAN_BRIDGE_FAILED', '现有 CLI 认证解析、网络连接或响应解析失败');
}

const { test } = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const ts = require('typescript')
const source = readFileSync(require.resolve('../src/utils/numberInventory.ts'), 'utf8')
const mod = {}
new Function('exports', ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText)(mod)
const parse = mod.parseNumberInventory
const url = 'https://example.invalid/api?p=1+2&items=a,b|c----a&raw=%2F#here'

test('preserves the literal URL, phone prefix and zeroes across text delimiters', () => {
  for (const sep of ['----',' | ','\t','   ',',','，']) {
    assert.deepEqual(parse('  +00 (123) 4-5' + sep + url + '  '), {
      entries: [{phone:'+0012345',apiUrl:url}], issues:[], duplicates:0
    })
  }
})
test('handles BOM, comments, CSV headers in either order and escaped quotes', () => {
  const source = '\ufeff# sheet\r\n\r\n"API 地址",号码,分组,国家\r\n"'+url+'","+12 345","组 ""A"", B",CN\r\n"not closed'
  assert.deepEqual(parse(source),{
    entries:[{phone:'+12345',apiUrl:url,group:'组 "A", B',country:'CN'}],
    issues:[{line:5,code:'format'}],duplicates:0
  })
  assert.deepEqual(parse('phone,apiUrl\n12345,'+url).entries,[{phone:'12345',apiUrl:url}])
  assert.deepEqual(parse('phone_number\tAPI_URL\tgroup\n01234\thttp://host.invalid:9999/item\tTest').entries,
    [{phone:'01234',apiUrl:'http://host.invalid:9999/item',group:'Test'}])
})
test('json rows, named collections and malformed input', () => {
  const rows = [{号码:'01234',接口地址:url},[23456,'http://two.invalid','CN','B'],'34567|http://three.invalid',null]
  const expected = { entries:[{phone:'01234',apiUrl:url},{phone:'23456',apiUrl:'http://two.invalid',country:'CN',group:'B'},
    {phone:'34567',apiUrl:'http://three.invalid'}],issues:[{line:4,code:'format'}],duplicates:0 }
  for (const input of [rows, {items:rows},{list:rows},{data:rows}]) assert.deepEqual(parse(JSON.stringify(input)),expected)
  assert.deepEqual(parse('[invalid'), {entries:[],issues:[{line:1,code:'format'}],duplicates:0})
})
test('deduplicates normalized pairs and detects both one-to-many conflicts', () => {
  const result = parse(['12345|https://A.invalid','+1 2345|https://a.invalid:443/',
    '12345|https://b.invalid','23456|https://a.invalid','23456|https://b.invalid'].join('\n'))
  assert.deepEqual(result, {
    entries:[{phone:'12345',apiUrl:'https://A.invalid'},{phone:'23456',apiUrl:'https://b.invalid'}],
    issues:[{line:3,code:'conflict'},{line:4,code:'conflict'}],duplicates:1
  })
})
test('rejects malformed or credentialed URLs without echoing any submitted value', () => {
  for (const value of ['', 'ftp://example.invalid', 'http:///host', 'https://@host', 'https://name:secret@host',
      'https://domain.invalid:99999/', 'https://example.invalid:0', 'https://domain.invalid:', 'https://a..invalid', 'https://x.invalid/a b', 'https://x.invalid/a%XY', 'https://x.invalid\\path']) {
    assert.deepEqual(parse('12345|'+value), {entries:[],issues:[{line:1,code:'url'}],duplicates:0})
  }
})
test('validates phone syntax and exact 5–15 digit limits', () => {
  for (const phone of ['', '1234', '1234567890123456', '+1+23456', '12A34']) {
    assert.deepEqual(parse(phone+'|'+url).issues, [{line:1,code:'phone'}])
  }
  for (const phone of ['12345', '+123456789012345']) assert.equal(parse(phone+'|'+url).entries[0].phone,phone)
  assert.deepEqual(parse(' \r\n'), {entries:[],issues:[],duplicates:0})
})

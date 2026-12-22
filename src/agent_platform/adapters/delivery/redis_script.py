"""固定受信 Lua：先校验再持久预留，脚本错误不假装回滚，也不重复追加。"""

# Lua 的原子性只保证不交错，不提供回滚。预留状态在业务写入之前保存，
# 任一后续失败保持 RESERVED；再次执行只能返回 UNKNOWN，不能再次追加。
REDIS_DELIVERY_SCRIPT = r"""
local key, marker = KEYS[1], KEYS[2]
local expected, expires, kind, value, score, fields_json = ARGV[1], tonumber(ARGV[2]), ARGV[3], ARGV[4], ARGV[5], ARGV[6]
local clock = redis.call('TIME')
local now = tonumber(clock[1])*1000 + math.floor(tonumber(clock[2])/1000)
if expires <= now then return {'EXPIRED', ''} end
if key == marker or string.sub(key,1,14) == '__ap_delivery:' then return {'CONFLICT', ''} end
local mt = redis.call('TYPE', marker).ok
if mt ~= 'none' and mt ~= 'hash' then return {'CONFLICT', ''} end
if mt == 'hash' then
  if redis.call('HGET',marker,'digest') ~= expected then return {'CONFLICT',''} end
  if redis.call('HGET',marker,'state') == 'DONE' then
    return {'SENT', redis.call('HGET',marker,'receipt') or ''}
  end
  return {'UNKNOWN',''}
end
local kt = redis.call('TYPE',key).ok
if kt ~= 'none' and kt ~= kind then return {'WRONGTYPE',''} end
local fields = cjson.decode(fields_json)
local args = {}
for name, content in pairs(fields) do
  if type(name) ~= 'string' or type(content) ~= 'string' then return {'INVALID',''} end
  table.insert(args,name); table.insert(args,content)
end
if (kind == 'hash' or kind == 'stream') and #args == 0 then return {'INVALID',''} end
if kind == 'zset' and not tonumber(score) then return {'INVALID',''} end
if kind ~= 'string' and kind ~= 'hash' and kind ~= 'list' and kind ~= 'set' and kind ~= 'zset' and kind ~= 'stream' then return {'INVALID',''} end
local oldttl = redis.call('PTTL',key)
local dataexpires = expires
if kind ~= 'string' and oldttl > 0 and now + oldttl > dataexpires then dataexpires = now + oldttl end
local reserved = redis.pcall('HSET', marker, 'digest',expected,'state','RESERVED')
if type(reserved) == 'table' and reserved.err then return {'UNKNOWN',''} end
local marked = redis.pcall('PEXPIREAT',marker,expires)
if type(marked) == 'table' and marked.err then return {'UNKNOWN',''} end
local result
if kind == 'string' then result = redis.pcall('SET',key,value)
elseif kind == 'hash' then result = redis.pcall('HSET',key,unpack(args))
elseif kind == 'list' then result = redis.pcall('RPUSH',key,value)
elseif kind == 'set' then result = redis.pcall('SADD',key,value)
elseif kind == 'zset' then result = redis.pcall('ZADD',key,score,value)
else result = redis.pcall('XADD',key,'*',unpack(args)) end
if type(result) == 'table' and result.err then return {'UNKNOWN',''} end
local expired = redis.pcall('PEXPIREAT',key,dataexpires)
if type(expired) == 'table' and expired.err then return {'UNKNOWN',''} end
local receipt = type(result) == 'table' and result.ok or tostring(result)
local complete = redis.pcall('HSET',marker,'state','DONE','receipt',receipt)
if type(complete) == 'table' and complete.err then return {'UNKNOWN',''} end
return {'SENT',receipt}
"""

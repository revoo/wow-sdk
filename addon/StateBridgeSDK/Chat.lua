-- Passive serialization of CHAT_MSG_PARTY and CHAT_MSG_PARTY_LEADER.
local _, NS = ...
local queue, current, slotAt, frameNo = {}, nil, -1, 0
local nextId, dropped = 0, 0
local MAX_BYTES, MAX_CHUNKS, CHUNK_BYTES = 180, 120, 30
local TAG, TWO24 = 0xCB0000, 16777216

local function readable(value)
  if not issecretvalue then return true end
  local ok, secret = pcall(issecretvalue, value)
  return ok and not secret
end

local function clean(text)
  text = text:gsub("|c%x%x%x%x%x%x%x%x(.-)|r", "%1")
  text = text:gsub("|H.-|h%[(.-)%]|h", "%1")
  return text:gsub("|T.-|t", ""):gsub("%z", "")
end

local function hash24(s)
  local h = 0
  for i = 1, #s do h = (h * 31 + s:byte(i)) % TWO24 end
  return h
end

function NS.resetChat()
  queue, current, slotAt = {}, nil, -1
end

function NS.chatDropped() return dropped end

local function enqueue(text, sender)
  local paired, own = NS.chatIdentities()
  if not readable(text) or type(text) ~= "string" then return end
  text = clean(text)
  if #text == 0 then return end
  local truncated = #text > MAX_BYTES
  if truncated then
    local endByte = MAX_BYTES
    while text:byte(endByte + 1) >= 128 and text:byte(endByte + 1) <= 191 do
      endByte = endByte - 1
      if endByte == 0 then return end
    end
    text = text:sub(1, endByte)
  end
  local len = #text
  local chunks = math.ceil(len / CHUNK_BYTES)
  local id = nextId
  nextId = (nextId + 1) % 4096
  if #queue + chunks * 2 > MAX_CHUNKS then
    dropped = dropped + 1
    return
  end

  local guidKnown = readable(sender) and type(sender) == "string" and sender ~= ""
  local pairedKnown, ownKnown = guidKnown and paired ~= nil, guidKnown and own ~= nil
  local flags = ((pairedKnown and sender == paired) and 1 or 0)
    + ((ownKnown and sender == own) and 2 or 0)
    + (truncated and 4 or 0) + (guidKnown and 8 or 0)
  local meta = id + len * 4096 + flags * 1048576
  local senderHash = guidKnown and hash24(sender) or 0
  local header = TAG + 64 + (pairedKnown and 2048 or 0) + (ownKnown and 4096 or 0)
  local packets = {}
  for chunk = 0, chunks - 1 do
    local packet = {header + chunk * 256, meta, senderHash}
    for cell = 0, 9 do
      local pos = chunk * CHUNK_BYTES + cell * 3 + 1
      local r, g, b = text:byte(pos, pos + 2)
      packet[4 + cell] = (r or 0) + (g or 0) * 256 + (b or 0) * 65536
    end
    packets[#packets + 1] = packet
  end
  for _ = 1, 2 do
    for _, packet in ipairs(packets) do queue[#queue + 1] = packet end
  end
end

function NS.paintChat(write)
  local now = GetTime()
  if slotAt < 0 or now < slotAt or now - slotAt >= 0.12 then
    slotAt, frameNo = now, (frameNo + 1) % 64
    current = table.remove(queue, 1)
  end
  write(89, (current and current[1] or TAG) + frameNo)
  for i = 2, 13 do write(88 + i, current and current[i] or 0) end
end

local events = CreateFrame("Frame")
events:RegisterEvent("CHAT_MSG_PARTY")
events:RegisterEvent("CHAT_MSG_PARTY_LEADER")
events:SetScript("OnEvent", function(_, _, text, _, _, _, _, _, _, _, _, _, _, guid)
  local ok = pcall(enqueue, text, guid)
  if not ok then dropped = dropped + 1 end
end)

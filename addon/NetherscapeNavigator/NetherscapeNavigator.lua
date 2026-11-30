-- Netherscape Navigator: encodes player position and quest log into a strip of coloured
-- blocks along the top-left edge of the screen. A Linux helper screenshots
-- that strip and serves a live web page. Display-only: nothing is ever sent
-- back to WoW.
--
-- Strip layout (each block BLOCK x BLOCK physical pixels, one row; BLOCK is 1, 2 or 4,
-- set with /nav size, and the reader measures it from the marker):
--   block 0 = magenta marker, block 1 = green marker
--   blocks 2..9    = position payload (11 bytes)
--   blocks 10..25  = calibration greys (n*17, n = 0..15) so the reader can undo
--                    gamma/brightness/contrast settings
--   blocks 26..    = text chunk payload (CHUNK_BYTES bytes)
-- Every block carries 3 nibbles (R, G, B; value = nibble*17), high nibble first.
--
-- Position payload: [1] seq [2,3] uiMapID [4,5] x [6,7] y [8,9] facing
--                   [10] flags [11] checksum
-- Chunk payload:    [1] content version [2] chunk index [3] chunk count
--                   [4,5] data length [6..] data, last 2 bytes = 16-bit sum
-- To keep the strip calm, the position blocks only change when you move, and the chunk
-- blocks are switched off once the text has been sent a few times (it is re-sent when it
-- changes, and briefly every RESEND seconds in case the reader started late).

local BLOCK = 2                                -- default; NetherscapeNavigatorDB.blockSize overrides
local OFFSET_X = 8                             -- keep clear of a rounded window corner
local INTERVAL = 0.1
local ROUNDS = 3                               -- full sends after each change
local RESEND = 15
local POS_BYTES = 11
local POS_BLOCKS = 8
local NUM_CAL = 16
local CHUNK_BYTES = 288                        -- multiple of 3 nibbles -> 192 blocks
local CHUNK_BLOCKS = CHUNK_BYTES * 2 / 3
local CHUNK_DATA = CHUNK_BYTES - 7             -- header 5 + checksum 2
local POS_START = 2
local CAL_START = POS_START + POS_BLOCKS
local CHUNK_START = CAL_START + NUM_CAL
local TOTAL_BLOCKS = CHUNK_START + CHUNK_BLOCKS

local frame = CreateFrame("Frame", "NetherscapeNavigatorStrip", UIParent)
frame:SetFrameStrata("TOOLTIP")
frame:SetFrameLevel(10000)
frame:SetIgnoreParentScale(true)

local blocks = {}
for i = 0, TOTAL_BLOCKS - 1 do
    local t = frame:CreateTexture(nil, "OVERLAY")
    t:SetColorTexture(0, 0, 0, 1)
    if t.SetSnapToPixelGrid then
        t:SetSnapToPixelGrid(false)
        t:SetTexelSnappingBias(0)
    end
    blocks[i] = t
end
blocks[0]:SetColorTexture(1, 0, 1, 1)
blocks[1]:SetColorTexture(0, 1, 0, 1)
for n = 0, NUM_CAL - 1 do
    local v = n * 17 / 255
    blocks[CAL_START + n]:SetColorTexture(v, v, v, 1)
end

local function Layout()
    frame:ClearAllPoints()
    frame:SetPoint("TOPLEFT", UIParent, "TOPLEFT", OFFSET_X, 0)
    frame:SetSize(TOTAL_BLOCKS * BLOCK, BLOCK)
    for i = 0, TOTAL_BLOCKS - 1 do
        blocks[i]:SetSize(BLOCK, BLOCK)
        blocks[i]:ClearAllPoints()
        blocks[i]:SetPoint("TOPLEFT", frame, "TOPLEFT", i * BLOCK, 0)
    end
end

local chunkShown = true
local function ShowChunkBlocks(on)
    if on == chunkShown then return end
    chunkShown = on
    for i = CHUNK_START, TOTAL_BLOCKS - 1 do blocks[i]:SetShown(on) end
end

local function SetBlockSize(n)
    BLOCK = (n == 1 or n == 4) and n or 2
    Layout()
end

-- Make one UI unit equal one physical pixel so blocks land on exact pixels.
local function UpdateScale()
    local _, physH = GetPhysicalScreenSize()
    if physH and physH > 0 then
        frame:SetScale(768 / physH)
    end
end

-- Paint a byte array into blocks starting at block index `start`.
local function Paint(bytes, nbytes, start, nblocks)
    local nib = {}
    for i = 1, nbytes do
        local b = bytes[i] or 0
        nib[#nib + 1] = math.floor(b / 16)
        nib[#nib + 1] = b % 16
    end
    for b = 0, nblocks - 1 do
        local r = nib[b * 3 + 1] or 0
        local g = nib[b * 3 + 2] or 0
        local bl = nib[b * 3 + 3] or 0
        blocks[start + b]:SetColorTexture(r * 17 / 255, g * 17 / 255, bl * 17 / 255, 1)
    end
end

local function clamp16(v)
    return math.max(0, math.min(65535, math.floor(v + 0.5)))
end

------------------------------------------------------------------------------
-- Position
------------------------------------------------------------------------------
local seq = 0
local pos, lastPos = {}, ""

local function EncodePosition()
    local mapID = C_Map.GetBestMapForUnit("player") or 0
    local x, y, flags = 0, 0, 0
    if mapID > 0 then
        local p = C_Map.GetPlayerMapPosition(mapID, "player")
        if p then
            local px, py = p:GetXY()
            if px and py and (px > 0 or py > 0) then
                x, y = px, py
                flags = flags + 1
            end
        end
    end
    local facing = GetPlayerFacing()
    if facing then flags = flags + 2 else facing = 0 end
    if UnitAffectingCombat("player") then flags = flags + 4 end
    if UnitIsDeadOrGhost("player") then flags = flags + 8 end

    local function put16(i, v)
        v = clamp16(v)
        pos[i] = math.floor(v / 256)
        pos[i + 1] = v % 256
    end
    put16(2, mapID)
    put16(4, x * 65535)
    put16(6, y * 65535)
    put16(8, facing / (2 * math.pi) * 65535)
    pos[10] = flags
    local key = table.concat(pos, ",", 2, 10)
    if key == lastPos then return end          -- unchanged: leave the blocks as they are
    lastPos = key
    seq = (seq + 1) % 256
    pos[1] = seq
    local sum = 0
    for i = 1, 10 do sum = sum + pos[i] end
    pos[11] = (sum + 0xA5) % 256
    Paint(pos, POS_BYTES, POS_START, POS_BLOCKS)
end

------------------------------------------------------------------------------
-- Quest log -> text
-- Records separated by \30, fields by \31, objectives by \29.
-- Quest record:  Q \31 questID \31 level \31 title \31 state(C/F/-) \31 tracked(1/0) \31 header \31 objectives
--                 \31 areas ("uiMapID:x:y;..." -- the game's quest area centres, C_QuestLog.GetQuestsOnMap)
-- Objective:     done(1/0) .. text
-- Books record:  B \31 turned-in questIDs ("1,2,...") \31 held itemIDs (bags or bank)
------------------------------------------------------------------------------
local RS, FS, OS = "\30", "\31", "\29"
local _, ns = ...

local function clean(s)
    return (tostring(s or ""):gsub("[%c]", " "))
end

local function Objectives(questID, logIndex)
    local out = {}
    local objs = C_QuestLog and C_QuestLog.GetQuestObjectives and questID and questID > 0
        and C_QuestLog.GetQuestObjectives(questID)
    if objs and #objs > 0 then
        for _, o in ipairs(objs) do
            out[#out + 1] = (o.finished and "1" or "0") .. clean(o.text)
        end
    elseif GetNumQuestLeaderBoards then
        for j = 1, GetNumQuestLeaderBoards(logIndex) or 0 do
            local text, _, finished = GetQuestLogLeaderBoard(j, logIndex)
            out[#out + 1] = (finished and "1" or "0") .. clean(text)
        end
    end
    return table.concat(out, OS)
end

-- Quest area centres for every zone on the player's continent: questID -> { "map:x:y", ... }
local function QuestAreas()
    local out = {}
    if not (C_QuestLog and C_QuestLog.GetQuestsOnMap and C_Map and C_Map.GetMapInfo) then return out end
    local mapID = C_Map.GetBestMapForUnit("player")
    if not mapID then return out end
    local maps, cont = { [mapID] = true }, mapID
    for _ = 1, 6 do   -- walk up to the continent
        local info = C_Map.GetMapInfo(cont)
        if not info or info.mapType == 2 or not info.parentMapID or info.parentMapID == 0 then break end
        cont = info.parentMapID
    end
    if C_Map.GetMapChildrenInfo then
        for _, child in ipairs(C_Map.GetMapChildrenInfo(cont, nil, true) or {}) do
            if child.mapType == 3 then maps[child.mapID] = true end
        end
    end
    for m in pairs(maps) do
        for _, q in ipairs(C_QuestLog.GetQuestsOnMap(m) or {}) do
            if q.questID and q.x and q.y and not q.isMapIndicatorQuest then
                local t = out[q.questID] or {}
                t[#t + 1] = string.format("%d:%.4f:%.4f", m, q.x, q.y)
                out[q.questID] = t
            end
        end
    end
    return out
end

-- Which library books (Books.lua) this character has handed in, or is carrying
local function BooksRecord()
    local isDone = C_QuestLog and C_QuestLog.IsQuestFlaggedCompleted or IsQuestFlaggedCompleted
    local done, held = {}, {}
    for _, b in ipairs(ns.BOOKS or {}) do
        local item, quest = b[1], b[2]
        if isDone and isDone(quest) then
            done[#done + 1] = quest
        elseif GetItemCount and (GetItemCount(item, true) or 0) > 0 then
            held[#held + 1] = item
        end
    end
    return table.concat({ "B", table.concat(done, ","), table.concat(held, ",") }, FS)
end

local function BuildQuestText()
    local recs = {}
    local okBooks, books = pcall(BooksRecord)
    if okBooks then recs[1] = books end
    local okAreas, areas = pcall(QuestAreas)
    if not okAreas then areas = {} end
    local header = ""
    local Q = C_QuestLog
    local modern = Q and Q.GetInfo and Q.GetNumQuestLogEntries
    local count = modern and Q.GetNumQuestLogEntries() or GetNumQuestLogEntries()
    for i = 1, count do
        local title, level, isHeader, isComplete, questID, tracked
        if modern then
            local info = Q.GetInfo(i)
            if info then
                title, level, isHeader, questID = info.title, info.level, info.isHeader, info.questID
                if not isHeader and questID then
                    if Q.IsFailed and Q.IsFailed(questID) then isComplete = -1
                    elseif Q.IsComplete and Q.IsComplete(questID) then isComplete = 1 end
                    tracked = Q.GetQuestWatchType and Q.GetQuestWatchType(questID) ~= nil
                end
            end
        else
            local _
            title, level, _, isHeader, _, isComplete, _, questID = GetQuestLogTitle(i)
            tracked = IsQuestWatched and IsQuestWatched(i)
        end
        if isHeader then
            header = clean(title)
        elseif title then
            local state = (isComplete == 1 or isComplete == true) and "C"
                or (isComplete == -1) and "F" or "-"
            tracked = tracked and "1" or "0"
            recs[#recs + 1] = table.concat({ "Q", questID or 0, level or 0, clean(title), state,
                tracked, header, Objectives(questID, i),
                table.concat(areas[questID] or {}, ";") }, FS)
        end
    end
    return table.concat(recs, RS)
end

------------------------------------------------------------------------------
-- Chunked transmission of the text
------------------------------------------------------------------------------
local text, version, chunkIndex, numChunks = nil, math.random(0, 255), 0, 1
local sendsLeft, sinceSend = 0, 0
local questDirty = true
local chunk = {}

local function RefreshQuests()
    questDirty = false
    local ok, t = pcall(BuildQuestText)
    if not ok then t = "E" .. FS .. clean(t) end
    if t ~= text then
        text = t
        version = (version + 1) % 256
        numChunks = math.max(1, math.ceil(#text / CHUNK_DATA))
        chunkIndex = 0
        sendsLeft = numChunks * ROUNDS
    end
end

local function EncodeChunk(dt)
    if not text then return end -- quest log not read yet
    sinceSend = sinceSend + dt
    if sendsLeft <= 0 then
        if sinceSend < RESEND then return end
        sendsLeft = numChunks                  -- periodic single round
    end
    ShowChunkBlocks(true)
    sendsLeft = sendsLeft - 1
    sinceSend = 0
    if sendsLeft == 0 then C_Timer.After(INTERVAL * 1.5, function() if sendsLeft == 0 then ShowChunkBlocks(false) end end) end
    local startByte = chunkIndex * CHUNK_DATA + 1
    local part = text:sub(startByte, startByte + CHUNK_DATA - 1)
    local n = #part
    chunk[1] = version
    chunk[2] = chunkIndex
    chunk[3] = numChunks
    chunk[4] = math.floor(n / 256)
    chunk[5] = n % 256
    for i = 1, CHUNK_DATA do
        chunk[5 + i] = (i <= n) and part:byte(i) or 0
    end
    local sum = 0
    for i = 1, CHUNK_BYTES - 2 do sum = sum + chunk[i] end
    sum = sum % 65536
    chunk[CHUNK_BYTES - 1] = math.floor(sum / 256)
    chunk[CHUNK_BYTES] = sum % 256
    Paint(chunk, CHUNK_BYTES, CHUNK_START, CHUNK_BLOCKS)
    chunkIndex = (chunkIndex + 1) % numChunks
end

------------------------------------------------------------------------------
local elapsed, questElapsed = 0, 0
frame:SetScript("OnUpdate", function(_, dt)
    elapsed = elapsed + dt
    questElapsed = questElapsed + dt
    if elapsed >= INTERVAL then
        elapsed = 0
        -- quest events can fire in bursts; rebuild at most twice a second
        if questDirty and questElapsed >= 0.5 then
            questElapsed = 0
            RefreshQuests()
        end
        EncodePosition()
        EncodeChunk(INTERVAL)
    end
end)

for _, ev in ipairs({ "PLAYER_ENTERING_WORLD", "UI_SCALE_CHANGED", "DISPLAY_SIZE_CHANGED",
    "QUEST_LOG_UPDATE", "UNIT_QUEST_LOG_CHANGED", "QUEST_WATCH_LIST_CHANGED", "QUEST_WATCH_UPDATE",
    "ZONE_CHANGED_NEW_AREA", "QUEST_POI_UPDATE", "QUEST_TURNED_IN", "BAG_UPDATE_DELAYED" }) do
    pcall(frame.RegisterEvent, frame, ev) -- some events may not exist in this client
end
frame:SetScript("OnEvent", function(_, event)
    if event == "PLAYER_ENTERING_WORLD" or event == "UI_SCALE_CHANGED" or event == "DISPLAY_SIZE_CHANGED" then
        if event == "PLAYER_ENTERING_WORLD" and NetherscapeNavigatorDB then
            SetBlockSize(NetherscapeNavigatorDB.blockSize)   -- saved variables are loaded by now
        end
        UpdateScale()
    end
    questDirty = true
end)
Layout()
UpdateScale()

------------------------------------------------------------------------------
-- Townsfolk export: vendors, trainers, flight masters... from Questie's NPC
-- database, written to NetherscapeNavigatorDB (SavedVariables) as one JSON string. WoW only
-- writes SavedVariables on /reload or logout, so it reaches the web page then.
------------------------------------------------------------------------------
local EXPORT_VERSION = 1
local KINDS = {   -- key, Questie npcFlags name
    { "vendor", "VENDOR" }, { "repair", "REPAIR" }, { "innkeeper", "INNKEEPER" },
    { "banker", "BANKER" }, { "auctioneer", "AUCTIONEER" }, { "flight", "FLIGHT_MASTER" },
    { "stable", "STABLEMASTER" }, { "trainer", "TRAINER" }, { "battlemaster", "BATTLEMASTER" },
}
local SPIRIT_HEALER = 6491
local CLASS_NAMES = { WARRIOR = "warrior", PALADIN = "paladin", HUNTER = "hunter", ROGUE = "rogue",
    PRIEST = "priest", SHAMAN = "shaman", MAGE = "mage", WARLOCK = "warlock", DRUID = "druid" }

local function jstr(v)
    v = tostring(v or "")
    v = v:gsub('[%c"\\]', function(c)
        if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
        return string.format("\\u%04x", c:byte())
    end)
    return '"' .. v .. '"'
end

local function QuestieDBModule()
    local loader = _G.QuestieLoader
    if not loader then return end
    local ok, db = pcall(loader.ImportModule, loader, "QuestieDB")
    if ok and db and db.NPCPointers and db.QueryNPCSingle and db.npcFlags then return db end
end

-- spawns { [areaID] = { {x, y}, ... } } -> JSON; a walker's path (many points) becomes its middle point
local function SpawnsJSON(spawns)
    local parts = {}
    for areaID, coords in pairs(spawns or {}) do
        local pts = {}
        for _, c in ipairs(coords) do
            if c[1] and c[1] >= 0 then pts[#pts + 1] = c end
        end
        if #pts > 6 then
            local sx, sy = 0, 0
            for _, c in ipairs(pts) do sx, sy = sx + c[1], sy + c[2] end
            sx, sy = sx / #pts, sy / #pts
            local best, bd
            for _, c in ipairs(pts) do
                local d = (c[1] - sx) ^ 2 + (c[2] - sy) ^ 2
                if not bd or d < bd then best, bd = c, d end
            end
            pts = { best }
        end
        if #pts > 0 then
            local cs = {}
            for _, c in ipairs(pts) do cs[#cs + 1] = string.format("[%.2f,%.2f]", c[1], c[2]) end
            parts[#parts + 1] = string.format('"%d":[%s]', areaID, table.concat(cs, ","))
        end
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

local exporting = false
local function ExportTownsfolk(force)
    if exporting then return end
    local QDB = QuestieDBModule()
    if not QDB then return false end
    local faction = UnitFactionGroup("player") == "Horde" and "H" or "A"
    local _, class = UnitClass("player")
    local meta = (C_AddOns and C_AddOns.GetAddOnMetadata) or GetAddOnMetadata
    local key = table.concat({ EXPORT_VERSION, faction, class or "?",
        meta and (meta("Questie", "Version") or "") or "" }, ":")
    NetherscapeNavigatorDB = NetherscapeNavigatorDB or {}
    if not force and NetherscapeNavigatorDB.townsfolkKey == key then return true end
    exporting = true
    local flags = QDB.npcFlags
    local ids = {}
    for id in pairs(QDB.NPCPointers) do ids[#ids + 1] = id end
    local out, i = {}, 0
    local worker = CreateFrame("Frame")
    worker:SetScript("OnUpdate", function(self)
        for _ = 1, 400 do
            i = i + 1
            local id = ids[i]
            if not id then
                self:SetScript("OnUpdate", nil)
                NetherscapeNavigatorDB.townsfolk = '{"faction":"' .. faction .. '","class":"' .. (class or "") ..
                    '","npcs":[' .. table.concat(out, ",") .. "]}"
                NetherscapeNavigatorDB.townsfolkKey = key
                exporting = false
                print(string.format("|cff7b5cffNetherscape Navigator|r: exported %d townsfolk. They'll show on the map after your next /reload or logout.", #out))
                return
            end
            local f = QDB.QueryNPCSingle(id, "npcFlags") or 0
            local kinds = {}
            for _, k in ipairs(KINDS) do
                local mask = flags[k[2]]
                if mask and bit.band(f, mask) ~= 0 then kinds[#kinds + 1] = k[1] end
            end
            if id == SPIRIT_HEALER then kinds[#kinds + 1] = "spirit" end
            if #kinds > 0 then
                local name = QDB.QueryNPCSingle(id, "name") or ""
                local friendly = QDB.QueryNPCSingle(id, "friendlyToFaction") or ""
                if name:sub(1, 5) ~= "[DND]" and (id == SPIRIT_HEALER or friendly:find(faction, 1, true)) then
                    local sub = QDB.QueryNPCSingle(id, "subName") or ""
                    for n, kind in ipairs(kinds) do   -- trainers: your class's, or a profession's
                        if kind == "trainer" then
                            local s, cls = sub:lower()
                            for token, cname in pairs(CLASS_NAMES) do
                                if s:find(cname, 1, true) then cls = token break end
                            end
                            kinds[n] = (cls == nil) and "profTrainer" or (cls == class) and "classTrainer" or "otherClass"
                        end
                    end
                    out[#out + 1] = string.format('{"id":%d,"name":%s,"sub":%s,"kinds":["%s"],"spawns":%s}',
                        id, jstr(name), jstr(sub), table.concat(kinds, '","'), SpawnsJSON(QDB.QueryNPCSingle(id, "spawns")))
                end
            end
        end
    end)
    return true
end

-- Questie builds its database a little after login: try for a minute
local exportTries = 0
local exportTimer = CreateFrame("Frame")
exportTimer.t = 0
exportTimer:SetScript("OnUpdate", function(self, dt)
    self.t = self.t + dt
    if self.t < 5 then return end
    self.t = 0
    exportTries = exportTries + 1
    if ExportTownsfolk(false) ~= false or exportTries >= 12 then self:SetScript("OnUpdate", nil) end
end)

SLASH_NETHERSCAPE1 = "/netherscape"
SLASH_NETHERSCAPE2 = "/nav"
SlashCmdList.NETHERSCAPE = function(msg)
    local size = msg:match("^size%s+(%d)$")
    if size then
        NetherscapeNavigatorDB = NetherscapeNavigatorDB or {}
        NetherscapeNavigatorDB.blockSize = tonumber(size)
        SetBlockSize(tonumber(size))
        print("|cff7b5cffNetherscape Navigator|r: strip blocks are now " .. BLOCK .. " px.")
        return
    end
    if msg == "export" then
        if ExportTownsfolk(true) == false then print("|cff7b5cffNetherscape Navigator|r: Questie's database isn't available.") end
        return
    end
    if frame:IsShown() then frame:Hide() else frame:Show() end
    print("|cff7b5cffNetherscape Navigator|r strip " .. (frame:IsShown() and "shown" or "hidden"))
end

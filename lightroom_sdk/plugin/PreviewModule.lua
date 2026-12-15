-- PreviewModule.lua
-- Preview and thumbnail generation API wrapper for Phase 4

-- Lazy imports to avoid loading issues
local LrApplication = nil
local LrTasks = import 'LrTasks'
local LrProgressScope = nil
local LrStringUtils = nil

-- Get ErrorUtils from global state (created in PluginInit.lua)
local function getErrorUtils()
    if _G.LightroomPythonBridge and _G.LightroomPythonBridge.ErrorUtils then
        return _G.LightroomPythonBridge.ErrorUtils
    end
    -- Minimal fallback if global not available
    return {
        safeCall = function(func, ...) return LrTasks.pcall(func, ...) end,
        createError = function(code, message) return { error = { code = code or "ERROR", message = message or "An error occurred", severity = "error" } } end,
        createSuccess = function(result) return { result = result or {} } end,
        wrapCallback = function(callback) return callback end,
        validateRequired = function() return true end,
        CODES = { MISSING_PARAM = "MISSING_PARAM" }
    }
end

local ErrorUtils = getErrorUtils()

-- Lazy load Lightroom modules
local function ensureLrModules()
    if not LrApplication then
        LrApplication = import 'LrApplication'
    end
    if not LrProgressScope then
        LrProgressScope = import 'LrProgressScope'
    end
    if not LrStringUtils then
        LrStringUtils = import 'LrStringUtils'
    end
end

-- Get logger from global state (defensive)
local function getLogger()
    if _G.LightroomPythonBridge and _G.LightroomPythonBridge.logger then
        return _G.LightroomPythonBridge.logger
    end
    local LrLogger = import 'LrLogger'
    local logger = LrLogger('PreviewModule')
    logger:enable("logfile")
    return logger
end

local PreviewModule = {}

local PREVIEW_TIMEOUT = 60  -- seconds to wait for a thumbnail before giving up
local EXPORT_TIMEOUT = 100  -- seconds; must stay below the 120 s client timeout of preview.generatePreview
local SIZE_PRESETS = { small = 240, medium = 640, large = 1600 }

-- Render the photo with its CURRENT develop settings via a quick export to a
-- temporary JPEG. Unlike requestJpegThumbnail this does not depend on
-- Lightroom's preview cache, which is invalidated by every develop change and
-- only rebuilt when the photo is shown on screen (stale image or
-- "error loading thumb"). Must be called from an async task, outside of
-- catalog read/write access.
local function renderViaExport(photo, pixelSize, quality)
    local LrExportSession = import 'LrExportSession'
    local LrPathUtils = import 'LrPathUtils'
    local LrFileUtils = import 'LrFileUtils'

    local dir = LrPathUtils.child(LrPathUtils.getStandardFilePath("temp"), "lr-cli-preview")
    LrFileUtils.createAllDirectories(dir)

    -- API quality is 0-100, export settings expect 0.0-1.0
    local q = (tonumber(quality) or 90) / 100

    local session = LrExportSession({
        photosToExport = { photo },
        exportSettings = {
            LR_export_destinationType = "specificFolder",
            LR_export_destinationPathPrefix = dir,
            LR_export_useSubfolder = false,
            -- "rename": parallel requests for photos with the same file name must not share a file
            LR_collisionHandling = "rename",
            LR_renamingTokensOn = true,
            LR_tokens = "{{image_name}}_preview",
            LR_extensionCase = "lowercase",
            LR_format = "JPEG",
            LR_jpeg_quality = q,
            LR_export_colorSpace = "sRGB",
            LR_size_doConstrain = true,
            LR_size_doNotEnlarge = true,
            LR_size_resizeType = "longEdge",
            LR_size_maxWidth = pixelSize,
            LR_size_maxHeight = pixelSize,
            LR_size_units = "pixels",
            LR_size_resolution = 72,
            LR_outputSharpeningOn = false,
            LR_minimizeEmbeddedMetadata = true,
            LR_removeLocationMetadata = true,
            LR_useWatermark = false,
            LR_reimportExportedPhoto = false,
            LR_includeVideoFiles = false,
        },
    })

    session:doExportOnCurrentTask()

    for _, rendition in session:renditions() do
        local ok, pathOrMessage = rendition:waitForRender()
        if not ok then
            return nil, "export failed: " .. tostring(pathOrMessage)
        end
        local f = io.open(pathOrMessage, "rb")
        if not f then
            LrFileUtils.delete(pathOrMessage)
            return nil, "cannot open exported file"
        end
        local data = f:read("*a")
        f:close()
        LrFileUtils.delete(pathOrMessage)
        return data, nil
    end
    return nil, "export produced no rendition"
end

-- Run renderViaExport with a time limit: Lightroom may show a modal dialog (e.g. "AI Updates
-- Recommended") and block the export until the user answers it.
-- Returns data, errorMessage, timedOut.
local function renderViaExportWithTimeout(photo, pixelSize, quality)
    local finished, ok, data, err = false, nil, nil, nil
    LrTasks.startAsyncTask(function()
        ok, data, err = LrTasks.pcall(renderViaExport, photo, pixelSize, quality)
        finished = true
    end)

    local waited = 0
    while not finished do
        if waited >= EXPORT_TIMEOUT then
            return nil, "timed out after " .. EXPORT_TIMEOUT .. "s", true
        end
        LrTasks.sleep(0.1)
        waited = waited + 0.1
    end
    if not ok then return nil, tostring(data), false end
    return data, err, false
end

-- Legacy path: Lightroom's cached thumbnail. Returns data, errorCode, errorMessage.
local function renderViaThumbnail(catalog, photo, pixelSize, progressScope, logger)
    local done = false
    local jpegData, previewError = nil, nil
    -- Keep the request handle referenced; otherwise Lightroom may cancel the request
    local thumbRequest

    catalog:withReadAccessDo(function()
        thumbRequest = photo:requestJpegThumbnail(pixelSize, pixelSize, function(jpg, errorMessage)
            if errorMessage then
                previewError = errorMessage
            else
                jpegData = jpg
            end
            done = true
        end)
    end)

    local waited = 0
    while not done do
        LrTasks.sleep(0.1)
        waited = waited + 0.1
        if waited >= PREVIEW_TIMEOUT then
            previewError = "timed out after " .. PREVIEW_TIMEOUT .. "s"
            break
        end
        if progressScope:isCanceled() then
            logger:info("Preview generation cancelled by user")
            return nil, "CANCELLED", "Preview generation cancelled by user"
        end
    end

    thumbRequest = nil
    if previewError then
        logger:error("Preview generation error: " .. previewError)
        return nil, "GENERATION_FAILED", "Failed to generate preview: " .. previewError
    end
    if not jpegData then
        return nil, "NO_DATA", "Preview generation returned no data"
    end
    return jpegData
end

-- Generate JPEG preview
-- params.renderMode: "export" (default, current develop settings) or
--                    "thumbnail" (Lightroom preview cache, legacy behaviour)
function PreviewModule.generatePreview(params, callback)
    ensureLrModules()
    local logger = getLogger()
    local photoId = params.photoId
    local size = params.size or "large"  -- small, medium, large, or custom number
    local quality = params.quality or 90
    local base64Encode = params.base64 ~= false  -- default to true
    local renderMode = params.renderMode or "export"

    if not photoId then
        callback({ error = { code = "MISSING_PHOTO_ID", message = "Photo ID is required" } })
        return
    end

    local pixelSize = SIZE_PRESETS[size] or tonumber(size)
    if not pixelSize then
        callback({
            error = {
                code = "INVALID_SIZE",
                message = "Size must be 'small', 'medium', 'large', or a number"
            }
        })
        return
    end

    if renderMode ~= "export" and renderMode ~= "thumbnail" then
        callback({
            error = {
                code = "INVALID_RENDER_MODE",
                message = "renderMode must be 'export' or 'thumbnail'"
            }
        })
        return
    end

    logger:debug("Generating preview for photo: " .. photoId .. " (size: " .. pixelSize .. ", mode: " .. renderMode .. ")")

    LrTasks.startAsyncTask(function()
        local catalog = LrApplication.activeCatalog()
        local photo = nil
        catalog:withReadAccessDo(function()
            photo = catalog:getPhotoByLocalId(tonumber(photoId))
        end)

        if not photo then
            callback({
                error = {
                    code = "PHOTO_NOT_FOUND",
                    message = "Photo with ID " .. photoId .. " not found"
                }
            })
            return
        end

        local progressScope = LrProgressScope({
            title = "Generating Preview",
            caption = "Generating " .. pixelSize .. "px preview..."
        })
        progressScope:setPortionComplete(0.1)

        local jpegData = nil
        local usedMode = renderMode

        if renderMode == "export" then
            local data, err, timedOut = renderViaExportWithTimeout(photo, pixelSize, quality)
            if timedOut then
                logger:error("Export preview " .. err)
                progressScope:done()
                callback({
                    error = {
                        code = "EXPORT_TIMEOUT",
                        message = "Preview export " .. err .. ". Lightroom may be waiting for an answer in a dialog "
                            .. "(e.g. 'AI Updates Recommended'). Check the Lightroom window."
                    }
                })
                return
            end
            if data then
                jpegData = data
            else
                logger:error("Export preview failed (" .. tostring(err) .. "), falling back to thumbnail")
                usedMode = "thumbnail"
            end
        end

        if not jpegData then
            local errCode, errMessage
            jpegData, errCode, errMessage = renderViaThumbnail(catalog, photo, pixelSize, progressScope, logger)
            if not jpegData then
                progressScope:done()
                callback({ error = { code = errCode, message = errMessage } })
                return
            end
        end

        progressScope:setCaption("Processing preview data...")
        progressScope:setPortionComplete(0.8)

        local info = {
            photoId = photoId,
            size = pixelSize,
            format = "jpeg",
            quality = quality,
            dataSize = string.len(jpegData),
            base64Encoded = base64Encode,
            timestamp = os.time(),
            renderMode = usedMode,
        }

        -- Check if data is too large for single JSON message (>10MB when base64 encoded)
        local base64Size = math.ceil(string.len(jpegData) * 4 / 3)  -- base64 is ~33% larger
        if base64Size > 10 * 1024 * 1024 then
            -- For large data: return metadata only, client will request chunks separately
            logger:info("Large preview detected (" .. base64Size .. " bytes base64), using chunked transfer")

            if not _G.LightroomPythonBridge.previewCache then
                _G.LightroomPythonBridge.previewCache = {}
            end

            local previewId = photoId .. "_" .. os.time()
            _G.LightroomPythonBridge.previewCache[previewId] = {
                data = jpegData,
                base64Encoded = base64Encode,
                timestamp = os.time(),
                size = string.len(jpegData)
            }

            progressScope:setPortionComplete(1.0)
            progressScope:done()

            info.transferMode = "chunked"
            callback({
                result = {
                    preview = "CHUNKED_TRANSFER",
                    previewId = previewId,
                    chunkSize = 1024 * 1024,  -- 1MB chunks
                    info = info
                }
            })
        else
            local previewData = jpegData
            if base64Encode then
                previewData = LrStringUtils.encodeBase64(jpegData)
            end

            progressScope:setPortionComplete(1.0)
            progressScope:done()

            logger:info("Generated " .. pixelSize .. "px preview via " .. usedMode .. " (" .. string.len(jpegData) .. " bytes)")

            info.transferMode = "direct"
            callback({ result = { preview = previewData, info = info } })
        end
    end)
end

-- Generate multiple previews (batch operation)
function PreviewModule.generateBatchPreviews(params, callback)
    ensureLrModules()
    local logger = getLogger()
    local photoIds = params.photoIds
    local size = params.size or "medium"
    local quality = params.quality or 90
    local base64Encode = params.base64 ~= false  -- default to true
    
    if not photoIds or type(photoIds) ~= "table" or #photoIds == 0 then
        callback({
            error = {
                code = "MISSING_PHOTO_IDS",
                message = "Photo IDs array is required"
            }
        })
        return
    end
    
    logger:info("Generating batch previews for " .. #photoIds .. " photos")
    
    LrTasks.startAsyncTask(function()
        local catalog = LrApplication.activeCatalog()
        
        catalog:withReadAccessDo(function()
            local results = {}
        
            -- Determine pixel size
        local pixelSize = SIZE_PRESETS[size] or tonumber(size)
        if not pixelSize then
            callback({
                error = {
                    code = "INVALID_SIZE",
                    message = "Size must be 'small', 'medium', 'large', or a number"
                }
            })
            return
        end
        
        local progressScope = LrProgressScope({
            title = "Batch Preview Generation",
            caption = "Preparing batch preview generation..."
        })
            
            for i, photoId in ipairs(photoIds) do
                if progressScope:isCanceled() then
                    logger:info("Batch preview generation cancelled by user")
                    break
                end
                
                progressScope:setCaption("Generating preview " .. i .. " of " .. #photoIds)
                progressScope:setPortionComplete(i / #photoIds)
                
                local photo = catalog:getPhotoByLocalId(tonumber(photoId))
                
                if not photo then
                    table.insert(results, {
                        photoId = photoId,
                        success = false,
                        error = "Photo not found"
                    })
                else
                    -- Generate preview for this photo
                    local previewGenerated = false
                    local previewError = nil
                    local jpegData = nil
                    
                    local thumbRequest = photo:requestJpegThumbnail(pixelSize, pixelSize, function(jpg, errorMessage)
                        if errorMessage then
                            previewError = errorMessage
                        else
                            jpegData = jpg
                        end
                        previewGenerated = true
                    end)
                    
                    -- Wait for async operation (with timeout)
                    local waited = 0
                    while not previewGenerated do
                        LrTasks.sleep(0.1)
                        waited = waited + 0.1
                        if waited >= PREVIEW_TIMEOUT or progressScope:isCanceled() then
                            previewError = previewError or "timed out or cancelled"
                            break
                        end
                    end
                    thumbRequest = nil
                    
                    if previewError or not jpegData then
                        table.insert(results, {
                            photoId = photoId,
                            success = false,
                            error = previewError or "No data returned"
                        })
                    else
                        local previewData = jpegData
                        if base64Encode then
                            previewData = LrStringUtils.encodeBase64(jpegData)
                        end
                        
                        table.insert(results, {
                            photoId = photoId,
                            success = true,
                            preview = previewData,
                            size = pixelSize,
                            dataSize = string.len(jpegData),
                            base64Encoded = base64Encode
                        })
                    end
                end
                
                LrTasks.yield()
            end
            
            progressScope:setCaption("Batch preview generation complete")
            progressScope:setPortionComplete(1.0)
        
        progressScope:done()
        
        local successCount = 0
        for _, result in ipairs(results) do
            if result.success then
                successCount = successCount + 1
            end
        end
        
        logger:info("Batch preview generation completed: " .. successCount .. "/" .. #results .. " successful")
        
        callback({
            result = {
                processed = #results,
                successful = successCount,
                results = results
            }
        })
        end)
    end)
end

-- Get preview info without generating
function PreviewModule.getPreviewInfo(params, callback)
    ensureLrModules()
    local logger = getLogger()
    local photoId = params.photoId
    
    if not photoId then
        callback({
            error = {
                code = "MISSING_PHOTO_ID",
                message = "Photo ID is required"
            }
        })
        return
    end
    
    logger:debug("Getting preview info for photo: " .. photoId)
    
    LrTasks.startAsyncTask(function()
        local catalog = LrApplication.activeCatalog()
        
        catalog:withReadAccessDo(function()
            local photo = catalog:getPhotoByLocalId(tonumber(photoId))
            
            if not photo then
                callback({
                    error = {
                        code = "PHOTO_NOT_FOUND",
                        message = "Photo with ID " .. photoId .. " not found"
                    }
                })
                return
            end
            
            -- Get basic photo dimensions and format info
            local metadata = photo:getRawMetadata("dimensions")
            local fileFormat = photo:getRawMetadata("fileFormat")
            
            local previewInfo = {
                photoId = photoId,
                filename = photo:getFormattedMetadata("fileName"),
                fileFormat = fileFormat,
                dimensions = metadata,
                originalWidth = metadata and metadata.width or nil,
                originalHeight = metadata and metadata.height or nil,
                availableSizes = SIZE_PRESETS
            }
            
            logger:debug("Retrieved preview info for: " .. previewInfo.filename)
            
            callback({
                result = previewInfo
            })
        end)
    end)
end

-- Get preview chunk for large data transfer
function PreviewModule.getPreviewChunk(params, callback)
    local logger = getLogger()
    local previewId = params.previewId
    local chunkIndex = params.chunkIndex or 0
    local chunkSize = params.chunkSize or (1024 * 1024)  -- 1MB default
    
    if not previewId then
        callback({
            error = {
                code = "MISSING_PREVIEW_ID",
                message = "Preview ID is required"
            }
        })
        return
    end
    
    if not _G.LightroomPythonBridge.previewCache then
        callback({
            error = {
                code = "NO_CACHE",
                message = "Preview cache not initialized"
            }
        })
        return
    end
    
    local cachedPreview = _G.LightroomPythonBridge.previewCache[previewId]
    if not cachedPreview then
        callback({
            error = {
                code = "PREVIEW_NOT_FOUND",
                message = "Preview with ID " .. previewId .. " not found in cache"
            }
        })
        return
    end
    
    logger:debug("Getting chunk " .. chunkIndex .. " for preview: " .. previewId)
    
    local data = cachedPreview.data
    if cachedPreview.base64Encoded then
        data = LrStringUtils.encodeBase64(data)
    end
    
    local startPos = (chunkIndex * chunkSize) + 1
    local endPos = math.min(startPos + chunkSize - 1, string.len(data))
    local chunk = string.sub(data, startPos, endPos)
    local isLastChunk = (endPos >= string.len(data))
    
    logger:debug("Chunk " .. chunkIndex .. ": " .. string.len(chunk) .. " bytes, last=" .. tostring(isLastChunk))
    
    callback({
        result = {
            chunk = chunk,
            chunkIndex = chunkIndex,
            isLastChunk = isLastChunk,
            totalSize = string.len(data),
            chunkSize = string.len(chunk)
        }
    })
    
    -- Clean up cache if this was the last chunk
    if isLastChunk then
        _G.LightroomPythonBridge.previewCache[previewId] = nil
        logger:debug("Cleaned up preview cache for: " .. previewId)
    end
end

return PreviewModule
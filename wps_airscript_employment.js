// 城治就业材料上报 → WPS 多维表格同步脚本（AirScript 1.0）
// 使用位置：金山文档 → 新建多维表格 → 更多 → 脚本 → AirScript脚本 → 新建脚本（默认 1.0）
// 粘贴后保存，点「复制脚本 webhook」，并在脚本编辑器右上角令牌图标创建脚本令牌
function out(obj) { return JSON.stringify(obj); }
function txt(v) { return v === undefined || v === null ? '' : String(v); }

function findSheetInfo(name) {
  var list = Application.Sheet.GetSheets() || [];
  for (var i = 0; i < list.length; i++) {
    if (txt(list[i].name) === name) return { id: list[i].id, name: txt(list[i].name) };
  }
  return null;
}

function ensureSheet(name) {
  var info = findSheetInfo(name);
  if (!info) {
    Application.Sheet.CreateSheet({
      Name: name,
      Fields: [
        { name: '上报编号', type: 'MultiLineText' },
        { name: '填报人', type: 'MultiLineText' },
        { name: '登录账号', type: 'MultiLineText' },
        { name: '专业', type: 'MultiLineText' },
        { name: '材料类别', type: 'MultiLineText' },
        { name: '企业/单位', type: 'MultiLineText' },
        { name: '材料份数', type: 'Number' },
        { name: '相关链接', type: 'MultiLineText' },
        { name: '备注', type: 'MultiLineText' },
        { name: '上传时间', type: 'MultiLineText' },
        { name: '图片张数', type: 'Number' },
        { name: '材料图片', type: 'Attachment' }
      ],
      Views: [{ name: '表格视图', type: 'Grid' }]
    });
    info = findSheetInfo(name);
  }
  if (!info) throw new Error('未找到数据表：' + name);
  var defs = [
    ['上报编号', 'MultiLineText'], ['填报人', 'MultiLineText'], ['登录账号', 'MultiLineText'],
    ['专业', 'MultiLineText'], ['材料类别', 'MultiLineText'], ['企业/单位', 'MultiLineText'],
    ['材料份数', 'Number'], ['相关链接', 'MultiLineText'], ['备注', 'MultiLineText'],
    ['上传时间', 'MultiLineText'], ['图片张数', 'Number'], ['材料图片', 'Attachment']
  ];
  try {
    var existing = Application.Field.GetFields({ SheetId: info.id }) || [];
    var has = {};
    for (var i = 0; i < existing.length; i++) has[txt(existing[i].name)] = true;
    var add = [];
    for (var j = 0; j < defs.length; j++) {
      if (!has[defs[j][0]]) add.push({ name: defs[j][0], type: defs[j][1] });
    }
    if (add.length) Application.Field.CreateFields({ SheetId: info.id, Fields: add });
  } catch (e) {}
  return info;
}

function sheetObj(nameOrId) {
  try {
    var list = Application.Sheet.GetSheets() || [];
    for (var i = 0; i < list.length; i++) {
      if (txt(list[i].id) === txt(nameOrId) || txt(list[i].name) === txt(nameOrId)) {
        return Application.Sheets(txt(list[i].name));
      }
    }
  } catch (e) {}
  return Application.Sheets(nameOrId);
}

var curSheetName = '就业材料上报';
function attRange(recId, withAt) {
  var col = withAt ? '@材料图片' : '材料图片';
  return sheetObj(curSheetName).RecordRange(String(recId), col);
}

function writeAtt(recId, files) {
  if (!files || !files.length) return;
  var items = [];
  for (var i = 0; i < files.length; i++) {
    var f = files[i];
    items.push({
      fileData: f.data_url || ('data:' + (f.mime || 'image/jpeg') + ';base64,' + f.base64),
      fileName: f.name || ('image_' + i + '.jpg')
    });
  }
  var val = DBCellValue(items);
  try { attRange(recId, true).Value = val; }
  catch (e) { attRange(recId, false).Value = val; }
}

function collectAtt(v, result, depth) {
  if (!v || depth > 6) return;
  if (Object.prototype.toString.call(v) === '[object Array]') {
    for (var i = 0; i < v.length; i++) collectAtt(v[i], result, depth + 1);
    return;
  }
  if (typeof v === 'object') {
    var url = v.LinkUrl || v.linkUrl || '';
    if (url) {
      result.push({ name: txt(v.FileName || v.fileName || 'image.jpg'), url: txt(url) });
      return;
    }
    for (var k in v) {
      if (Object.prototype.hasOwnProperty.call(v, k)) collectAtt(v[k], result, depth + 1);
    }
  }
}

function readAtt(recId) {
  var raw;
  try { raw = attRange(recId, true).Value; }
  catch (e) { raw = attRange(recId, false).Value; }
  var result = [];
  collectAtt(raw, result, 0);
  return result;
}

function findBySubmissionId(sid, subId) {
  try {
    var r = Application.Record.GetRecords({
      SheetId: sid, MaxRecords: 2,
      Filter: { mode: 'AND', criteria: [{ field: '上报编号', op: 'Equals', values: [String(subId)] }] }
    });
    var arr = r && r.records ? r.records : [];
    if (arr.length) return txt(arr[0].id || arr[0].recordId);
  } catch (e) {}
  try {
    var r2 = Application.Record.GetRecords({ SheetId: sid, MaxRecords: 200, Fields: ['上报编号'] });
    var arr2 = r2 && r2.records ? r2.records : [];
    for (var i = 0; i < arr2.length; i++) {
      var f = arr2[i].fields || {};
      if (txt(f['上报编号']) === String(subId)) return txt(arr2[i].id);
    }
  } catch (e2) {}
  return '';
}

function extractNewId(res) {
  if (!res) return '';
  if (res.records && res.records[0]) return txt(res.records[0].id || res.records[0].recordId);
  if (Object.prototype.toString.call(res) === '[object Array]' && res[0]) return txt(res[0].id || res[0].recordId || res[0].Id);
  return txt(res.id || res.recordId || res.RecordId);
}

function handle() {
  var a = Context.argv || {};
  var sheetName = a.sheet_name || '就业材料上报';
  curSheetName = sheetName;
  if (a.action === 'ping') {
    var info0 = ensureSheet(sheetName);
    return { ok: true, message: '连接成功，工作表已准备好：' + sheetName, sheet_id: txt(info0.id), sheet_name: sheetName };
  }
  var subId = txt(a.submission_id);
  if (!subId) return { ok: false, message: '缺少上报编号 submission_id' };
  var info = ensureSheet(sheetName);
  curSheetName = info.name;

  if (a.action === 'urls') {
    var rid0 = txt(a.record_id);
    if (!rid0) return { ok: false, message: '缺少 WPS 记录编号 record_id' };
    return { ok: true, files: readAtt(rid0) };
  }

  if (a.action === 'sync') {
    var files = a.files || [];
    if (typeof files === 'string') files = JSON.parse(files);
    var fields = {
      '上报编号': subId,
      '填报人': txt(a.uploader_name),
      '登录账号': txt(a.uploader_username),
      '专业': txt(a.major),
      '材料类别': txt(a.category),
      '企业/单位': txt(a.company_name),
      '材料份数': Number(a.item_count || 1),
      '相关链接': txt(a.links),
      '备注': txt(a.remark),
      '上传时间': txt(a.created_at),
      '图片张数': files.length ? files.length : Number(a.image_count || 0)
    };
    var recId = findBySubmissionId(info.id, subId);
    if (recId) {
      Application.Record.UpdateRecords({ SheetId: info.id, Records: [{ id: recId, fields: fields }] });
    } else {
      var created = Application.Record.CreateRecords({ SheetId: info.id, Records: [{ fields: fields }] });
      recId = extractNewId(created) || findBySubmissionId(info.id, subId);
    }
    if (!recId) throw new Error('已提交新增命令，但没拿到记录编号；重试会按上报编号去重，不会产生重复行');
    writeAtt(recId, files);
    var saved = files.length ? readAtt(recId) : [];
    if (files.length && saved.length < files.length) {
      throw new Error('附件回读数量不一致：应传 ' + files.length + ' 张，WPS 读到 ' + saved.length + ' 张；服务器原图不删除');
    }
    return { ok: true, record_id: txt(recId), attachment_count: files.length ? saved.length : 0, sheet_name: curSheetName };
  }
  return { ok: false, message: '不支持的 action：' + txt(a.action) };
}

try {
  return out(handle());
} catch (e) {
  return out({ ok: false, message: txt(e && e.message ? e.message : e) });
}
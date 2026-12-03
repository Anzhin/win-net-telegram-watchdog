/**
 * Google Apps Script — резервный HTTP-ретранслятор сообщений в Telegram Bot API.
 *
 * Развёртывание:
 * 1. Создайте проект на https://script.google.com/
 * 2. Вставьте этот код в Code.gs.
 * 3. (Рекомендуется) В Project Settings -> Script Properties добавьте ключ RELAY_SECRET,
 *    чтобы закрыть endpoint от посторонних запросов, и передавайте &secret=... в URL.
 * 4. Нажмите Deploy -> New deployment -> Web app (Execute as: Me, Who has access: Anyone).
 * 5. Скопируйте полученный URL .../exec в переменную GOOGLE_RELAY_URL в файле .env.
 */

function doGet(e) {
  var params = (e && e.parameter) ? e.parameter : {};
  var token = params.token || "";
  var chatId = params.chat_id || "";
  var text = params.text || "";

  var expectedSecret = PropertiesService.getScriptProperties().getProperty("RELAY_SECRET");
  if (expectedSecret && params.secret !== expectedSecret) {
    return jsonResponse({ ok: false, error: "unauthorized" });
  }

  if (!token || !chatId || !text) {
    return jsonResponse({ ok: false, error: "missing required parameters: token, chat_id, text" });
  }

  var tgUrl = "https://api.telegram.org/bot" + encodeURIComponent(token) + "/sendMessage";
  var payload = {
    chat_id: String(chatId),
    text: String(text),
    parse_mode: "HTML"
  };

  try {
    var resp = UrlFetchApp.fetch(tgUrl, {
      method: "post",
      contentType: "application/json",
      payload: JSON.stringify(payload),
      muteHttpExceptions: true
    });
    return ContentService
      .createTextOutput(resp.getContentText())
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return jsonResponse({ ok: false, error: String(err) });
  }
}

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

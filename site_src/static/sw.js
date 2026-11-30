// TrendsIT 서비스워커(5단계 알림). 푸시 → 알림 표시, 알림 누름 → 그 주차 페이지.
// - 푸시를 받으면 내용이 깨져도 반드시 알림을 띄운다(iOS는 알림 없는 푸시가 몇 번 쌓이면 구독을 지움)
// - 여는 주소는 이 사이트 안 경로만(다른 출처 주소는 경로만 취함)
// - fetch 처리 없음: 캐시하지 않고 모든 요청은 그대로 네트워크로(/admin/의 로그인 흐름에 끼어들지 않음)
// 등록은 공개 페이지가 아니라 /admin/push/ 화면이 한다(공개 페이지에는 스크립트 없음).
"use strict";

function sitePath(u) {
  try {
    var x = new URL(u || "/", self.location.origin);
    return x.pathname + x.search + x.hash;
  } catch (e) {
    return "/";
  }
}

self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (event) { event.waitUntil(self.clients.claim()); });

self.addEventListener("push", function (event) {
  var d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = {}; }
  var n = (d && typeof d.notification === "object" && d.notification) || d || {};  // Declarative Web Push 형식 또는 평평한 형식
  var title = typeof n.title === "string" && n.title ? n.title : "TrendsIT";
  var opts = {
    body: typeof n.body === "string" ? n.body : "새 소식",
    icon: "/icon-192.png",
    lang: "ko",
    data: { url: sitePath(n.navigate || n.url) }
  };
  if (typeof n.tag === "string" && n.tag) opts.tag = n.tag;
  event.waitUntil(self.registration.showNotification(title, opts));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      var c = list[i];
      if (c.navigate && c.focus) {
        return c.navigate(url).then(function (w) { return (w || c).focus(); }).catch(function () { return self.clients.openWindow(url); });
      }
    }
    return self.clients.openWindow(url);
  }));
});

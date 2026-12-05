// 14_miniapp/static/wgs84.js — WGS84→GCJ02 坐标转换（国测局算法，标准实现）
// 为什么必须有它（工单 W2 关键修正）：navigator.geolocation 返回 WGS84 坐标，
// 而本系统点位库与高德瓦片均为 GCJ02（point_routes.py:23-24「gcj02 原值入库，
// 不做转换」——该口径指的是后端不做转换，浏览器定位入口的转换由前端补齐，
// 对应小程序 wx.getLocation({type:'gcj02'}) 的语义）。没有这一步，浏览器定位
// 建出的点相对瓦片整体偏移约 300-500m。
// 适用范围：中国境内经纬度（境外无偏移，恒等返回——算法对 out-of-china 点
// 不做偏移）。纯函数、无 DOM 依赖，可在 Node/浏览器直接单测。
(function () {
  'use strict';

  var PI = Math.PI;
  var A = 6378245.0;          // 长半轴（克拉索夫斯基椭球）
  var EE = 0.00669342162296594323; // 第一偏心率平方

  function outOfChina(lng, lat) {
    // 粗判：中国大陆（含海南/台湾）大致范围外不做偏移
    return (lng < 72.004 || lng > 137.8347 || lat < 0.8293 || lat > 55.8271);
  }

  function transformLat(x, y) {
    var ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
    ret += (20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0 / 3.0;
    ret += (20.0 * Math.sin(y * PI) + 40.0 * Math.sin(y / 3.0 * PI)) * 2.0 / 3.0;
    ret += (160.0 * Math.sin(y / 12.0 * PI) + 320 * Math.sin(y * PI / 30.0)) * 2.0 / 3.0;
    return ret;
  }

  function transformLng(x, y) {
    var ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
    ret += (20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0 / 3.0;
    ret += (20.0 * Math.sin(x * PI) + 40.0 * Math.sin(x / 3.0 * PI)) * 2.0 / 3.0;
    ret += (150.0 * Math.sin(x / 12.0 * PI) + 300.0 * Math.sin(x / 30.0 * PI)) * 2.0 / 3.0;
    return ret;
  }

  // WGS84 → GCJ02：{lng, lat} → {lng, lat}（境外点原样返回）
  function wgs84ToGcj02(lng, lat) {
    lng = Number(lng); lat = Number(lat);
    if (isNaN(lng) || isNaN(lat)) return { lng: lng, lat: lat };
    if (outOfChina(lng, lat)) return { lng: lng, lat: lat };
    var dLat = transformLat(lng - 105.0, lat - 35.0);
    var dLng = transformLng(lng - 105.0, lat - 35.0);
    var radLat = lat / 180.0 * PI;
    var magic = Math.sin(radLat);
    magic = 1 - EE * magic * magic;
    var sqrtMagic = Math.sqrt(magic);
    dLat = (dLat * 180.0) / ((A * (1 - EE)) / (magic * sqrtMagic) * PI);
    dLng = (dLng * 180.0) / (A / sqrtMagic * Math.cos(radLat) * PI);
    return { lng: lng + dLng, lat: lat + dLat };
  }

  // GCJ02 → WGS84 粗逆（迭代一次的本征近似，仅供「定位到当前位置」回显对照，
  // 本系统入库/上图全走 wgs84ToGcj02 单向，不依赖本函数的精度）
  function gcj02ToWgs84(lng, lat) {
    var gcj = wgs84ToGcj02(lng, lat);
    return { lng: lng * 2 - gcj.lng, lat: lat * 2 - gcj.lat };
  }

  window.__ghzWgs84 = { wgs84ToGcj02: wgs84ToGcj02, gcj02ToWgs84: gcj02ToWgs84, outOfChina: outOfChina };
})();

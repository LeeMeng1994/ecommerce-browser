import sys
import os
import json
import webview
import re
import threading
from pathlib import Path
import ctypes
from ctypes import wintypes

# ============ 单实例锁 ============
def ensure_single_instance():
    """确保只有一个实例运行"""
    mutex_name = "Global\\EcommerceBrowser_SingleInstance"
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, False, mutex_name)
    last_error = kernel32.GetLastError()
    if last_error == 183:  # ERROR_ALREADY_EXISTS
        # 找到已有窗口并置顶
        hwnd = ctypes.windll.user32.FindWindowW(None, APP_TITLE)
        if not hwnd:
            # 尝试找带平台后缀的标题
            for key in PLATFORMS:
                title = f"{APP_TITLE} - {PLATFORMS[key]['name']}"
                hwnd = ctypes.windll.user32.FindWindowW(None, title)
                if hwnd:
                    break
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        print("已有实例在运行，已激活")
        sys.exit(0)
    return mutex

# ============ 配置 ============
APP_TITLE = "电商聚合浏览器"
APP_WIDTH = 1400
APP_HEIGHT = 900

# 平台配置
PLATFORMS = {
    'taobao': {
        'name': '淘宝',
        'url': 'https://www.taobao.com',
        'color': '#ff5000',
        'icon': '🛒',
    },
    'jd': {
        'name': '京东',
        'url': 'https://www.jd.com',
        'color': '#e4393c',
        'icon': '📦',
    },
    'pdd': {
        'name': '拼多多',
        'url': 'https://www.pinduoduo.com',
        'color': '#e02e24',
        'icon': '🔴',
    },
    'douyin': {
        'name': '抖音商城',
        'url': 'https://www.douyin.com',
        'color': '#000000',
        'icon': '🎵',
    },
    'tmall': {
        'name': '天猫',
        'url': 'https://www.tmall.com',
        'color': '#ff0036',
        'icon': '🐱',
    },
}

DEFAULT_PLATFORM = 'taobao'

# 全局状态
window = None
current_platform = DEFAULT_PLATFORM
compare_list = []  # 对比列表 [{platform, title, price, url, time}]

# ============ JS 脚本 ============

# 链接拦截 - 阻止弹出新窗口
LINK_INTERCEPT_JS = r"""
(function() {
    if (window.__ec_interceptor_installed) return;
    window.__ec_interceptor_installed = true;
    
    var originalOpen = window.open;
    window.open = function(url, target, features) {
        if (url) window.location.href = url;
        return window;
    };
    
    window.location.assign = function(url) { window.location.href = url; };
    window.location.replace = function(url) { window.location.href = url; };
    
    document.addEventListener('click', function(e) {
        var el = e.target;
        for (var i = 0; i < 3 && el; i++) {
            if (el.tagName === 'A') {
                var href = el.href;
                var target = el.getAttribute('target');
                if (href && target === '_blank') {
                    e.preventDefault();
                    window.location.href = href;
                    return;
                }
                break;
            }
            el = el.parentElement;
        }
    }, true);
    
    var observer = new MutationObserver(function(mutations) {
        var links = document.querySelectorAll('a[target="_blank"]');
        for (var i = 0; i < links.length; i++) {
            links[i].setAttribute('target', '_self');
        }
    });
    if (document.body) {
        observer.observe(document.body, { childList: true, subtree: true });
    }
    
    console.log('电商浏览器: 链接拦截器已安装');
})();
"""

# 去广告/优化 JS
CLEANUP_JS = r"""
(function() {
    if (window.__ec_cleanup_installed) return;
    window.__ec_cleanup_installed = true;
    
    function removeAds() {
        var selectors = [
            '[class*="download"]',
            '[class*="app-banner"]',
            '[class*="open-app"]',
            '[class*="bottom-banner"]',
            '[class*="login-guide"]',
            '.guide-container',
            '[class*="tbh-fixed"]',
            '[class*="J_promotional"]',
            '[class*="pdd-app-download"]',
        ];
        selectors.forEach(function(sel) {
            var els = document.querySelectorAll(sel);
            els.forEach(function(el) {
                if (el && el.style) el.style.display = 'none';
            });
        });
    }
    
    setInterval(removeAds, 3000);
    removeAds();
    
    console.log('电商浏览器: 页面优化已应用');
})();
"""

# 商品对比按钮注入 JS
COMPARE_BUTTON_JS = r"""
(function() {
    if (window.__ec_compare_installed) return;
    window.__ec_compare_installed = true;
    
    window.__ec_addCompareButton = function() {
        // 检测是否在商品详情页
        var isProductPage = false;
        var title = '';
        var price = '';
        
        if (location.hostname.includes('taobao.com') && !location.hostname.includes('tmall.com')) {
            if (document.querySelector('[data-spm="detail"]') || location.pathname.includes('/item.htm')) {
                isProductPage = true;
                // 淘宝标题选择器
                var titleSelectors = [
                    'h1[data-spm]', '.tb-detail-hd h1', '.ItemTitle--mainTitle',
                    '[class*="title"] h1', '[class*="Title"] h1', 'h1'
                ];
                for (var i = 0; i < titleSelectors.length; i++) {
                    var el = document.querySelector(titleSelectors[i]);
                    if (el && el.textContent.trim().length > 5) {
                        var text = el.textContent.trim();
                        if (text.length < 100 && 
                            !text.match(/^[\d\s.,¥￥]+$/) && 
                            !text.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价/i)) {
                            title = text;
                            break;
                        }
                    }
                }
                // 淘宝价格选择器
                var priceSelectors = [
                    '.tb-rmb-num', '.notranslate', '.Price--priceInt',
                    '[class*="priceInt"]', '[class*="price"] [class*="price"]',
                    'span[class*="price"]'
                ];
                for (var i = 0; i < priceSelectors.length; i++) {
                    var els = document.querySelectorAll(priceSelectors[i]);
                    for (var j = 0; j < els.length; j++) {
                        var text = els[j].textContent.trim();
                        if (text && text.match(/^[\d.,]+$/)) {
                            price = text;
                            break;
                        }
                    }
                    if (price) break;
                }
                // 兜底
                if (!price && document.body) {
                    var bodyText = document.body.innerText || '';
                    var match = bodyText.match(/[¥￥]\s*([\d,]+\.?\d*)/);
                    if (match) price = match[1];
                }
                if ((!title || title.length < 5) && document.body) {
                    var bodyText = document.body.innerText || '';
                    var lines = bodyText.split(/\n/).filter(function(l) { 
                        var t = l.trim();
                        return t.length > 10 && t.length < 200 &&
                               !t.match(/^[\d\s.,¥￥]+$/) &&
                               !t.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|淘宝|天猫|收藏|加入购物车|立即购买|客服|评价|销量|店铺|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                    });
                    for (var i = 0; i < lines.length; i++) {
                        var line = lines[i].trim();
                        if (line.match(/旗舰店|专营店|品牌|正品|官方|包邮|Apple|iPhone|华为|小米|三星|OPPO|vivo|荣耀|红米|一加|魅族|努比亚|联想|戴尔|惠普|华硕|索尼|佳能|尼康|iPad|MacBook|AirPods|Watch/)) {
                            title = line;
                            break;
                        }
                    }
                    if (!title && lines.length > 0) {
                        lines.sort(function(a, b) { return b.length - a.length; });
                        title = lines[0].trim();
                    }
                }
            }
        } else if (location.hostname.includes('tmall.com')) {
            if (location.pathname.includes('/item.htm') || location.pathname.includes('/item_o.htm') || document.querySelector('[data-spm="detail"]')) {
                isProductPage = true;
                
                // 天猫标题 - 先尝试选择器
                var titleSelectors = [
                    'h1[data-spm]', '.tb-detail-hd h1', '.ItemTitle--mainTitle',
                    '.itemInfo-wrap h1', 'h1[class*="title"]', 'h1[class*="Title"]',
                    '[class*="itemInfo"] h1', '[class*="detail"] h1',
                    'h1', 'h2[class*="title"]', '[class*="sku-name"]'
                ];
                for (var i = 0; i < titleSelectors.length; i++) {
                    var el = document.querySelector(titleSelectors[i]);
                    if (el && el.textContent.trim().length > 5) {
                        var text = el.textContent.trim();
                        if (text.length < 100 && 
                            !text.match(/^[\d\s.,¥￥]+$/) && 
                            !text.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价/i)) {
                            title = text;
                            break;
                        }
                    }
                }
                
                // 天猫价格 - 先尝试选择器
                var priceSelectors = [
                    '.tm-price', '.tm-price-cur', '.tm-yen + .tm-price',
                    '.tm-promo-price .tm-price', '.notranslate', '.tb-rmb-num',
                    '[class*="Price--priceInt"]', '[class*="priceInt"]',
                    '[class*="price"] [class*="price"]', '[class*="price"]',
                    'span[class*="price"]', 'div[class*="price"]',
                    '[class*="tm-count"]', '[class*="tm-promo"]'
                ];
                for (var i = 0; i < priceSelectors.length; i++) {
                    var els = document.querySelectorAll(priceSelectors[i]);
                    for (var j = 0; j < els.length; j++) {
                        var text = els[j].textContent.trim();
                        if (text && text.match(/^[\d.,]+$/)) {
                            price = text;
                            break;
                        }
                    }
                    if (price) break;
                }
                
                // 兜底：从页面文本中提取
                if (document.body) {
                    var bodyText = document.body.innerText || '';
                    
                    // 提取价格：找 ¥ 或 ￥ 后面的数字
                    if (!price) {
                        var match = bodyText.match(/[¥￥]\s*([\d,]+\.?\d*)/);
                        if (match) price = match[1];
                    }
                    
                        // 提取标题：找包含"旗舰店"或常见品牌关键词的长文本
                    if (!title || title.length < 5) {
                        var lines = bodyText.split(/\n/).filter(function(l) { 
                            var t = l.trim();
                            return t.length > 10 && t.length < 200 &&
                                   !t.match(/^[\d\s.,¥￥]+$/) &&
                                   !t.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|天猫|收藏|加入购物车|立即购买|客服|评价|销量|店铺|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                        });
                        // 优先找包含商品特征的行
                        for (var i = 0; i < lines.length; i++) {
                            var line = lines[i].trim();
                            if (line.match(/旗舰店|专营店|品牌|正品|官方|包邮|Apple|iPhone|华为|小米|三星|OPPO|vivo|荣耀|红米|一加|魅族|努比亚|联想|戴尔|惠普|华硕|索尼|佳能|尼康|iPad|MacBook|AirPods|Watch/)) {
                                title = line;
                                break;
                            }
                        }
                        // 如果没找到特征行，取最长的行作为标题
                        if (!title && lines.length > 0) {
                            lines.sort(function(a, b) { return b.length - a.length; });
                            title = lines[0].trim();
                        }
                    }
                }
            }
        } else if (location.hostname.includes('jd.com')) {
            // 京东商品页检测 - 极度宽松
            var isJdItemPage = location.pathname.includes('/item/') || 
                               location.pathname.includes('/product/') ||
                               location.href.includes('item.jd.com') ||
                               location.href.includes('jd.com/item');
            // 检查是否有商品标题元素
            var hasJdTitle = document.querySelector('.sku-name, .p-name, [class*="sku-name"], [class*="itemInfo"] h1, h1[data-hook], [data-hook="product_title"], .product-title');
            // 或者检查URL模式
            if (isJdItemPage || hasJdTitle || location.href.match(/jd\.com\/(item|product)\//)) {
                isProductPage = true;
                console.log('京东商品页检测: isJdItemPage=' + isJdItemPage + ', hasJdTitle=' + !!hasJdTitle + ', href=' + location.href);
                // 标题选择器 - 大量备选
                var titleSelectors = [
                    '.sku-name', '.itemInfo-wrap h1', 'h1[data-hook]', 
                    '[class*="sku-name"]', '[class*="itemInfo"] h1', 
                    '.p-name', 'h1', 'h2', '[class*="title"]', '[class*="Title"]',
                    '[class*="name"]', '[class*="Name"]', '.item-title',
                    '.sku-name-wrapper', '.product-intro h1', '#name h1',
                    '[data-hook="product_title"]', '.product-title'
                ];
                for (var i = 0; i < titleSelectors.length; i++) {
                    var el = document.querySelector(titleSelectors[i]);
                    if (el && el.textContent.trim().length > 5) {
                        var text = el.textContent.trim();
                        // 过滤掉明显不是标题的内容
                        if (text.length < 150 && 
                            !text.match(/^[\d\s.,¥￥]+$/) && 
                            !text.match(/最小单价|计算器|到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|比上次|购物车|加入购物车|立即购买|收藏|关注店铺|客服|评价|销量|配送|送至|库存|白条|分期|优惠券|领券|降价通知|浏览|足迹|看了又看|价格走势|历史价格|降价提醒|到货通知|分享收藏|关注/i)) {
                            // 额外检查：确保不是工具/功能文本（包含"查看"+"价格"等组合）
                            if (!text.match(/查看.*价格|查看.*详情|价格.*走势|历史.*价格|降价.*提醒|到货.*通知|分享|收藏|关注|走势|行情|比价|对比|计算|单位|单价|最低|最高|平均/i)) {
                                title = text;
                                break;
                            }
                        }
                    }
                }
                // 价格选择器
                var priceSelectors = [
                    '.price .p-price .price', '.p-price .price', '.p-price', 
                    '[class*="price"] [class*="price"]', '[class*="p-price"]',
                    '.summary-price .price', '.dd .price', '[class*="price"]',
                    '.o-price', '.plus-price'
                ];
                for (var i = 0; i < priceSelectors.length; i++) {
                    var els = document.querySelectorAll(priceSelectors[i]);
                    for (var j = 0; j < els.length; j++) {
                        var text = els[j].textContent.trim();
                        if (text && text.match(/^[\d.,]+$/)) {
                            price = text;
                            break;
                        }
                    }
                    if (price) break;
                }
                // 兜底：从页面文本提取
                if (!price && document.body) {
                    var bodyText = document.body.innerText || '';
                    var match = bodyText.match(/[¥￥]\s*([\d,]+\.?\d*)/);
                    if (match) price = match[1];
                }
                if ((!title || title.length < 5) && document.body) {
                    var bodyText = document.body.innerText || '';
                    var lines = bodyText.split(/\n/).filter(function(l) { 
                        var t = l.trim();
                        return t.length > 10 && t.length < 200 &&
                               !t.match(/^[\d\s.,¥￥]+$/) &&
                               !t.match(/最小单价|计算器|到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|比上次|购物车|加入购物车|立即购买|收藏|关注店铺|客服|评价|销量|配送|送至|库存|白条|分期|优惠券|领券|降价通知|浏览|足迹|看了又看|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                    });
                    for (var i = 0; i < lines.length; i++) {
                        var line = lines[i].trim();
                        if (line.match(/京东|自营|旗舰店|专营店|品牌|正品|官方|包邮|Apple|iPhone|华为|小米|三星|OPPO|vivo|荣耀|红米|一加|魅族|努比亚|联想|戴尔|惠普|华硕|索尼|佳能|尼康|iPad|MacBook|AirPods|Watch/)) {
                            title = line;
                            break;
                        }
                    }
                    // 如果还是没找到，尝试找包含商品型号/规格特征的行
                    if (!title) {
                        for (var i = 0; i < lines.length; i++) {
                            var line = lines[i].trim();
                            // 匹配包含数字+单位 或 常见商品特征的行
                            if (line.match(/\d+\s*(GB|TB|英寸|寸|ml|L|kg|g|mm|cm|W|毫安|像素|核|代)/) ||
                                line.match(/(手机|电脑|笔记本|平板|耳机|手表|相机|电视|冰箱|空调|洗衣机|路由器|充电器|数据线|保护壳|贴膜)/)) {
                                title = line;
                                break;
                            }
                        }
                    }
                            var line = lines[i].trim();
                            // 匹配包含数字+单位 或 常见商品特征的行
                            if (line.match(/\d+\s*(GB|TB|英寸|寸|ml|L|kg|g|mm|cm|W|毫安|像素|核|代)/) ||
                                line.match(/(手机|电脑|笔记本|平板|耳机|手表|相机|电视|冰箱|空调|洗衣机|路由器|充电器|数据线|保护壳|贴膜)/)) {
                                title = line;
                                break;
                            }
                        }
                    }
                    if (!title && lines.length > 0) {
                        // 排除包含常见非标题关键词的行
                        var filteredLines = lines.filter(function(l) {
                            return !l.match(/购物车|加入购物车|立即购买|收藏|关注店铺|客服|评价|销量|配送|送至|库存|白条|分期|优惠券|领券|降价通知|比上次|浏览|足迹|看了又看|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                        });
                        if (filteredLines.length > 0) {
                            filteredLines.sort(function(a, b) { return b.length - a.length; });
                            title = filteredLines[0].trim();
                        } else {
                            lines.sort(function(a, b) { return b.length - a.length; });
                            title = lines[0].trim();
                        }
                    }
                }
            }
        } else if (location.hostname.includes('pinduoduo.com') || location.hostname.includes('yangkeduo.com')) {
            if (location.pathname.includes('/goods.html') || document.querySelector('[data-testid="goods-title"]')) {
                isProductPage = true;
                // 拼多多标题选择器
                var titleSelectors = [
                    '[data-testid="goods-title"]', '.goods-title', '[class*="goods-title"]',
                    '[class*="title"] h1', 'h1[class*="title"]', 'h1'
                ];
                for (var i = 0; i < titleSelectors.length; i++) {
                    var el = document.querySelector(titleSelectors[i]);
                    if (el && el.textContent.trim().length > 5) {
                        var text = el.textContent.trim();
                        if (text.length < 100 && 
                            !text.match(/^[\d\s.,¥￥]+$/) && 
                            !text.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价/i)) {
                            title = text;
                            break;
                        }
                    }
                }
                // 拼多多价格选择器
                var priceSelectors = [
                    '[data-testid="goods-price"]', '.goods-price', '[class*="goods-price"]',
                    '[class*="price"] [class*="price"]', 'span[class*="price"]'
                ];
                for (var i = 0; i < priceSelectors.length; i++) {
                    var els = document.querySelectorAll(priceSelectors[i]);
                    for (var j = 0; j < els.length; j++) {
                        var text = els[j].textContent.trim();
                        if (text && text.match(/^[\d.,]+$/)) {
                            price = text;
                            break;
                        }
                    }
                    if (price) break;
                }
                // 兜底
                if (!price && document.body) {
                    var bodyText = document.body.innerText || '';
                    var match = bodyText.match(/[¥￥]\s*([\d,]+\.?\d*)/);
                    if (match) price = match[1];
                }
                if ((!title || title.length < 5) && document.body) {
                    var bodyText = document.body.innerText || '';
                    var lines = bodyText.split(/\n/).filter(function(l) { 
                        var t = l.trim();
                        return t.length > 10 && t.length < 200 &&
                               !t.match(/^[\d\s.,¥￥]+$/) &&
                               !t.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|拼多多|收藏|加入购物车|立即购买|客服|评价|销量|店铺|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                    });
                    for (var i = 0; i < lines.length; i++) {
                        var line = lines[i].trim();
                        if (line.match(/旗舰店|专营店|品牌|正品|官方|包邮|Apple|iPhone|华为|小米|三星|OPPO|vivo|荣耀|红米|一加|魅族|努比亚|联想|戴尔|惠普|华硕|索尼|佳能|尼康|iPad|MacBook|AirPods|Watch/)) {
                            title = line;
                            break;
                        }
                    }
                    if (!title && lines.length > 0) {
                        lines.sort(function(a, b) { return b.length - a.length; });
                        title = lines[0].trim();
                    }
                }
            }
        } else if (location.hostname.includes('douyin.com')) {
            if (location.pathname.includes('/product/') || document.querySelector('[data-e2e="product-title"]')) {
                isProductPage = true;
                // 抖音标题选择器
                var titleSelectors = [
                    '[data-e2e="product-title"]', '.product-title', '[class*="product-title"]',
                    '[class*="title"] h1', 'h1[class*="title"]', 'h1'
                ];
                for (var i = 0; i < titleSelectors.length; i++) {
                    var el = document.querySelector(titleSelectors[i]);
                    if (el && el.textContent.trim().length > 5) {
                        var text = el.textContent.trim();
                        if (text.length < 100 && 
                            !text.match(/^[\d\s.,¥￥]+$/) && 
                            !text.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价/i)) {
                            title = text;
                            break;
                        }
                    }
                }
                // 抖音价格选择器
                var priceSelectors = [
                    '[data-e2e="product-price"]', '.product-price', '[class*="product-price"]',
                    '[class*="price"] [class*="price"]', 'span[class*="price"]'
                ];
                for (var i = 0; i < priceSelectors.length; i++) {
                    var els = document.querySelectorAll(priceSelectors[i]);
                    for (var j = 0; j < els.length; j++) {
                        var text = els[j].textContent.trim();
                        if (text && text.match(/^[\d.,]+$/)) {
                            price = text;
                            break;
                        }
                    }
                    if (price) break;
                }
                // 兜底
                if (!price && document.body) {
                    var bodyText = document.body.innerText || '';
                    var match = bodyText.match(/[¥￥]\s*([\d,]+\.?\d*)/);
                    if (match) price = match[1];
                }
                if ((!title || title.length < 5) && document.body) {
                    var bodyText = document.body.innerText || '';
                    var lines = bodyText.split(/\n/).filter(function(l) { 
                        var t = l.trim();
                        return t.length > 10 && t.length < 200 &&
                               !t.match(/^[\d\s.,¥￥]+$/) &&
                               !t.match(/到手价|预估|优惠|券后|活动价|抢购价|满减|折扣|促销|领券|降价|抖音|收藏|加入购物车|立即购买|客服|评价|销量|店铺|已售|月销|人付款|发货|快递|物流|地址|保障|服务|承诺|规格|参数|详情|图文|晒图|追评|好评|差评|问大家/i);
                    });
                    for (var i = 0; i < lines.length; i++) {
                        var line = lines[i].trim();
                        if (line.match(/旗舰店|专营店|品牌|正品|官方|包邮/)) {
                            title = line;
                            break;
                        }
                    }
                    if (!title && lines.length > 0) {
                        lines.sort(function(a, b) { return b.length - a.length; });
                        title = lines[0].trim();
                    }
                }
            }
        }
        
        console.log('对比按钮检查: isProductPage=' + isProductPage + ', title=' + title + ', hasBody=' + !!document.body);
        
        if (!isProductPage || document.getElementById('ec-compare-btn')) {
            console.log('对比按钮: 跳过注入 (isProductPage=' + isProductPage + ', hasBtn=' + !!document.getElementById('ec-compare-btn') + ')');
            return;
        }
        
        if (!document.body) {
            console.log('对比按钮: document.body 不存在，跳过');
            return;
        }
        
        var btn = document.createElement('button');
        btn.id = 'ec-compare-btn';
        btn.innerHTML = '🔍 加入对比';
        btn.style.cssText = 'position:fixed; right:20px; top:70px; z-index:999999; background:linear-gradient(135deg,#ff5000,#ff8c00); color:white; border:none; padding:10px 18px; border-radius:20px; font-size:14px; font-weight:bold; cursor:pointer; box-shadow:0 4px 12px rgba(255,80,0,0.4); transition:all 0.3s;';
        btn.onmouseover = function() { this.style.transform='scale(1.05)'; };
        btn.onmouseout = function() { this.style.transform='scale(1)'; };
        btn.onclick = function() {
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.add_to_compare(title, price, location.href);
            }
            btn.innerHTML = '✅ 已加入';
            setTimeout(function() { btn.innerHTML = '🔍 加入对比'; }, 2000);
        };
        document.body.appendChild(btn);
        console.log('对比按钮: 已注入，title=' + title + ', price=' + price);
    }
    
    // 立即执行一次（如果body已存在）
    if (document.body) {
        __ec_addCompareButton();
    } else {
        // 等待body加载
        var checkBody = setInterval(function() {
            if (document.body) {
                clearInterval(checkBody);
                __ec_addCompareButton();
            }
        }, 500);
    }
    
    // 每2秒检测一次
    setInterval(__ec_addCompareButton, 2000);
    // 路由变化时也检测
    window.addEventListener('ec-route-change', function() {
        setTimeout(__ec_addCompareButton, 1500);
    });
    // 页面加载完成时也检测
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', __ec_addCompareButton);
    }
    
    console.log('电商浏览器: 对比按钮注入器已安装');
})();
"""

# SPA 路由监听
SPA_ROUTER_JS = r"""
(function() {
    if (window.__ec_router_installed) return;
    window.__ec_router_installed = true;
    
    var originalPushState = history.pushState;
    var originalReplaceState = history.replaceState;
    
    history.pushState = function() {
        originalPushState.apply(this, arguments);
        window.dispatchEvent(new Event('ec-route-change'));
    };
    
    history.replaceState = function() {
        originalReplaceState.apply(this, arguments);
        window.dispatchEvent(new Event('ec-route-change'));
    };
    
    window.addEventListener('popstate', function() {
        window.dispatchEvent(new Event('ec-route-change'));
    });
    
    window.addEventListener('ec-route-change', function() {
        setTimeout(function() {
            if (!document.getElementById('ec-toolbar')) {
                console.log('电商浏览器: 路由变化，重新注入工具栏');
                if (window.__ec_injectToolbar) window.__ec_injectToolbar();
            }
            // 路由变化后重新检测对比按钮
            setTimeout(__ec_addCompareButton, 1000);
        }, 1000);
    });
    
    console.log('电商浏览器: 路由监听器已安装');
})();
"""

# 工具栏 HTML
TOOLBAR_HTML = r"""
<div id="ec-toolbar" style="
    position: fixed;
    top: 0; left: 0; right: 0;
    height: 50px;
    background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
    color: white;
    display: flex;
    align-items: center;
    padding: 0 12px;
    z-index: 999999;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    font-size: 14px;
    box-shadow: 0 2px 10px rgba(0,0,0,0.4);
    user-select: none;
    gap: 6px;
">
    <span style="color: #00d4ff; font-weight: bold; font-size: 16px; margin-right: 10px; white-space: nowrap;">🛍️ 电商浏览器</span>
    
    <button id="ec-btn-back" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 7px 11px; border-radius: 6px; cursor: pointer; font-size: 16px; line-height: 1; transition: all 0.2s;" onmouseover="this.style.background='rgba(255,255,255,0.2)'" onmouseout="this.style.background='rgba(255,255,255,0.1)'">←</button>
    <button id="ec-btn-forward" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 7px 11px; border-radius: 6px; cursor: pointer; font-size: 16px; line-height: 1; transition: all 0.2s;" onmouseover="this.style.background='rgba(255,255,255,0.2)'" onmouseout="this.style.background='rgba(255,255,255,0.1)'">→</button>
    <button id="ec-btn-refresh" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 7px 11px; border-radius: 6px; cursor: pointer; font-size: 16px; line-height: 1; transition: all 0.2s;" onmouseover="this.style.background='rgba(255,255,255,0.2)'" onmouseout="this.style.background='rgba(255,255,255,0.1)'">⟳</button>
    
    <input type="text" id="ec-url" placeholder="输入链接或搜索关键词..." style="
        flex: 1; background: rgba(255,255,255,0.1); border: 1px solid rgba(255,255,255,0.15);
        color: white; padding: 8px 14px; border-radius: 20px;
        margin: 0 8px; font-size: 13px; outline: none;
        transition: all 0.2s;
    " onfocus="this.style.borderColor='rgba(0,212,255,0.5)'; this.style.background='rgba(255,255,255,0.15)'" onblur="this.style.borderColor='rgba(255,255,255,0.15)'; this.style.background='rgba(255,255,255,0.1)'">
    
    <div id="ec-platform-tabs" style="display: flex; gap: 4px; margin-right: 6px;">
        <button class="ec-tab" data-platform="taobao" style="background: #ff5000; border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s;">🛒 淘宝</button>
        <button class="ec-tab" data-platform="jd" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s;">📦 京东</button>
        <button class="ec-tab" data-platform="pdd" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s;">🔴 拼多多</button>
        <button class="ec-tab" data-platform="douyin" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s;">🎵 抖音</button>
        <button class="ec-tab" data-platform="tmall" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; transition: all 0.2s;">🐱 天猫</button>
    </div>
    
    <button id="ec-btn-topmost" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 7px 10px; border-radius: 6px; cursor: pointer; font-size: 14px; line-height: 1; transition: all 0.2s;" onmouseover="this.style.background='rgba(255,255,255,0.2)'" onmouseout="this.style.background='rgba(255,255,255,0.1)'" title="置顶">📌</button>
    <button id="ec-btn-fullscreen" style="background: rgba(255,255,255,0.1); border: none; color: white; padding: 7px 10px; border-radius: 6px; cursor: pointer; font-size: 14px; line-height: 1; transition: all 0.2s;" onmouseover="this.style.background='rgba(255,255,255,0.2)'" onmouseout="this.style.background='rgba(255,255,255,0.1)'" title="全屏">⛶</button>
</div>
<div id="ec-spacer" style="height: 50px;"></div>
"""

# 注入工具栏 JS
INJECT_TOOLBAR_JS = r"""
(function() {
    if (document.getElementById('ec-toolbar')) return;
    
    var div = document.createElement('div');
    div.innerHTML = `%s`;
    
    if (document.body) {
        document.body.insertBefore(div.firstElementChild, document.body.firstChild);
        var spacer = document.createElement('div');
        spacer.style.height = '50px';
        document.body.insertBefore(spacer, document.body.children[1] || null);
    }
    
    var style = document.createElement('style');
    style.textContent = 'body { padding-top: 50px !important; } #ec-toolbar { position: fixed !important; }';
    document.head.appendChild(style);
    
    function bindBtn(id, action) {
        var btn = document.getElementById(id);
        if (btn) {
            btn.addEventListener('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                if (window.pywebview && window.pywebview.api) {
                    window.pywebview.api[action]();
                }
            });
        }
    }
    
    bindBtn('ec-btn-back', 'go_back');
    bindBtn('ec-btn-forward', 'go_forward');
    bindBtn('ec-btn-refresh', 'refresh');
    bindBtn('ec-btn-topmost', 'toggle_topmost');
    bindBtn('ec-btn-fullscreen', 'toggle_fullscreen');
    
    // 平台切换标签
    var tabs = document.querySelectorAll('.ec-tab');
    tabs.forEach(function(tab) {
        tab.addEventListener('click', function(e) {
            e.preventDefault();
            e.stopPropagation();
            var platform = this.getAttribute('data-platform');
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.switch_platform(platform);
            }
        });
    });
    
    // 根据当前平台高亮标签
    function updateActiveTab() {
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.get_current_platform().then(function(platform) {
                var tabs = document.querySelectorAll('.ec-tab');
                var colors = {
                    'taobao': '#ff5000',
                    'jd': '#e4393c',
                    'pdd': '#e02e24',
                    'douyin': '#000000',
                    'tmall': '#ff0036'
                };
                tabs.forEach(function(tab) {
                    var p = tab.getAttribute('data-platform');
                    if (p === platform) {
                        tab.style.background = colors[p] || '#ff5000';
                        tab.style.fontWeight = 'bold';
                    } else {
                        tab.style.background = 'rgba(255,255,255,0.1)';
                        tab.style.fontWeight = '500';
                    }
                });
            }).catch(function(e) {
                console.log('获取当前平台失败:', e);
            });
        }
    }
    updateActiveTab();
    
    // 对比列表按钮
    var compareBtn = document.createElement('button');
    compareBtn.id = 'ec-compare-toggle-btn';
    compareBtn.innerHTML = '📊 对比';
    compareBtn.style.cssText = 'background: linear-gradient(135deg,#00d4ff,#0099cc); border: none; color: white; padding: 6px 12px; border-radius: 16px; cursor: pointer; font-size: 12px; font-weight: 500; margin-right: 6px; transition: all 0.2s; position:relative;';
    compareBtn.onmouseover = function() { this.style.transform='scale(1.05)'; };
    compareBtn.onmouseout = function() { this.style.transform='scale(1)'; };
    compareBtn.onclick = function(e) {
        e.preventDefault();
        e.stopPropagation();
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.toggle_compare_panel();
        }
    };
    var tabsContainer = document.getElementById('ec-platform-tabs');
    if (tabsContainer) {
        tabsContainer.parentNode.insertBefore(compareBtn, tabsContainer);
    }
    
    // 全局移除/跳转函数
    window.__ec_removeCompare = function(idx) {
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.remove_from_compare(idx).then(function(result) {
                console.log('删除结果:', result);
                // 直接刷新面板内容
                window.__ec_refreshComparePanel();
            });
        }
    };
    window.__ec_gotoCompare = function(idx) {
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.get_compare_list().then(function(items) {
                if (items && items[idx]) {
                    window.location.href = items[idx].url;
                }
            });
        }
    };
    // 刷新对比面板内容
    window.__ec_refreshComparePanel = function() {
        var content = document.getElementById('ec-compare-content');
        if (!content) return;
        
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.get_compare_list().then(function(items) {
                if (!items || items.length === 0) {
                    content.innerHTML = '<div style="text-align:center; color:#888; padding:40px 0;">暂无对比商品<br><br>在商品详情页点击"加入对比"按钮</div>';
                    // 更新徽章
                    var badge = document.getElementById('ec-compare-badge');
                    if (badge) badge.style.display = 'none';
                    return;
                }
                var html = '<div style="margin-bottom:12px;"><button id="ec-compare-clear" style="background:#ff4444; border:none; color:white; padding:6px 12px; border-radius:4px; cursor:pointer; font-size:12px;">清空列表</button></div>';
                var colors = {'taobao':'#ff5000','jd':'#e4393c','pdd':'#e02e24','douyin':'#888','tmall':'#ff0036'};
                items.forEach(function(item, idx) {
                    var color = colors[item.platform] || '#888';
                    var platformName = {'taobao':'淘宝','jd':'京东','pdd':'拼多多','douyin':'抖音','tmall':'天猫'}[item.platform] || item.platform;
                    html += '<div style="background:rgba(255,255,255,0.05); border-radius:8px; padding:12px; margin-bottom:10px; border-left:3px solid ' + color + ';">';
                    html += '<div style="display:flex; justify-content:space-between; align-items:start;">';
                    html += '<span style="background:' + color + '; color:white; padding:2px 8px; border-radius:4px; font-size:11px;">' + platformName + '</span>';
                    html += '<button onclick="window.__ec_removeCompare(' + idx + ')" style="background:none; border:none; color:#ff4444; cursor:pointer; font-size:16px;">×</button>';
                    html += '</div>';
                    html += '<div style="margin-top:8px; font-size:13px; line-height:1.4;">' + (item.title || '未知商品') + '</div>';
                    html += '<div style="margin-top:6px; color:#ff6b6b; font-size:16px; font-weight:bold;">¥' + (item.price || '???') + '</div>';
                    html += '<button onclick="window.__ec_gotoCompare(' + idx + ')" style="margin-top:8px; background:rgba(0,212,255,0.2); border:1px solid rgba(0,212,255,0.3); color:#00d4ff; padding:4px 12px; border-radius:4px; cursor:pointer; font-size:12px;">查看商品</button>';
                    html += '</div>';
                });
                content.innerHTML = html;
                
                document.getElementById('ec-compare-clear').onclick = function() {
                    if (window.pywebview && window.pywebview.api) {
                        window.pywebview.api.clear_compare().then(function() {
                            window.__ec_refreshComparePanel();
                        });
                    }
                };
                
                // 更新徽章
                var badge = document.getElementById('ec-compare-badge');
                if (badge) {
                    badge.textContent = items.length;
                    badge.style.display = items.length > 0 ? 'flex' : 'none';
                }
            });
        }
    };
    
    // 地址栏回车
    var urlInput = document.getElementById('ec-url');
    if (urlInput) {
        urlInput.addEventListener('keydown', function(e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                if (window.pywebview && window.pywebview.api) {
                    window.pywebview.api.navigate(this.value);
                }
            }
        });
    }
    
    console.log('电商浏览器: 工具栏已注入');
})();
""" % TOOLBAR_HTML.replace('`', '\\`').replace('$', '\\$')

# 快捷键
HOTKEY_JS = r"""
(function() {
    if (window.__ec_hotkey_installed) return;
    window.__ec_hotkey_installed = true;
    
    document.addEventListener('keydown', function(e) {
        if (!window.pywebview || !window.pywebview.api) return;
        
        if (e.key === 'F5') {
            e.preventDefault();
            window.pywebview.api.refresh();
            return;
        }
        if (e.key === 'F11') {
            e.preventDefault();
            window.pywebview.api.toggle_fullscreen();
            return;
        }
        if (e.altKey && e.key === 'ArrowLeft') {
            e.preventDefault();
            window.pywebview.api.go_back();
            return;
        }
        if (e.altKey && e.key === 'ArrowRight') {
            e.preventDefault();
            window.pywebview.api.go_forward();
            return;
        }
        if (e.altKey && e.key >= '1' && e.key <= '5') {
            e.preventDefault();
            var platforms = ['taobao', 'jd', 'pdd', 'douyin', 'tmall'];
            var idx = parseInt(e.key) - 1;
            if (platforms[idx]) {
                window.pywebview.api.switch_platform(platforms[idx]);
            }
            return;
        }
    });
    
    console.log('电商浏览器: 快捷键已绑定 (Alt+1~5切换平台)');
})();
"""

# ============ 辅助函数 ============

def get_script_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_user_data_dir():
    app_data = os.environ.get('APPDATA', os.path.expanduser('~'))
    data_dir = os.path.join(app_data, 'ecommerce-browser', 'data')
    if not os.path.exists(data_dir):
        os.makedirs(data_dir)
    return data_dir


def load_settings():
    settings_file = os.path.join(get_script_dir(), 'settings.json')
    if os.path.exists(settings_file):
        try:
            with open(settings_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            pass
    return {}


def save_settings(settings):
    settings_file = os.path.join(get_script_dir(), 'settings.json')
    try:
        with open(settings_file, 'w', encoding='utf-8') as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except:
        pass


# ============ API ============

class API:
    def go_back(self):
        global window
        if window:
            try:
                window.evaluate_js('history.back()')
            except Exception as e:
                print(f"返回失败: {e}")
        return "返回"
    
    def go_forward(self):
        global window
        if window:
            try:
                window.evaluate_js('history.forward()')
            except Exception as e:
                print(f"前进失败: {e}")
        return "前进"
    
    def refresh(self):
        global window
        if window:
            try:
                window.evaluate_js('location.reload()')
            except Exception as e:
                print(f"刷新失败: {e}")
        return "刷新"
    
    def navigate(self, url):
        global window
        if window:
            try:
                if not url.startswith(('http://', 'https://')):
                    platform = PLATFORMS.get(current_platform, PLATFORMS['taobao'])
                    search_url = platform['url']
                    if 'taobao' in search_url or 'tmall' in search_url:
                        url = f"https://s.taobao.com/search?q={url}"
                    elif 'jd' in search_url:
                        url = f"https://search.jd.com/Search?keyword={url}"
                    elif 'pinduoduo' in search_url:
                        url = f"https://mobile.yangkeduo.com/search_result.html?search_key={url}"
                    else:
                        url = f"https://www.douyin.com/search/{url}"
                window.load_url(url)
            except Exception as e:
                print(f"导航失败: {e}")
        return f"导航到: {url}"
    
    def switch_platform(self, platform_key):
        global window, current_platform
        if platform_key not in PLATFORMS:
            return f"未知平台: {platform_key}"
        
        current_platform = platform_key
        platform = PLATFORMS[platform_key]
        
        if window:
            try:
                window.load_url(platform['url'])
                window.title = f"{APP_TITLE} - {platform['name']}"
            except Exception as e:
                print(f"切换平台失败: {e}")
        
        return f"切换到: {platform['name']}"
    
    def toggle_topmost(self):
        global window
        if window:
            try:
                import ctypes
                hwnd = ctypes.windll.user32.FindWindowW(None, window.title)
                if hwnd:
                    is_topmost = ctypes.windll.user32.GetWindowLongW(hwnd, -20) & 0x00000008
                    if is_topmost:
                        ctypes.windll.user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                        return "取消置顶"
                    else:
                        ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                        return "窗口已置顶"
            except Exception as e:
                return f"置顶失败: {str(e)}"
        return "窗口未初始化"
    
    def toggle_fullscreen(self):
        global window
        if window:
            try:
                window.toggle_fullscreen()
            except Exception as e:
                print(f"全屏失败: {e}")
        return "全屏切换"
    
    def get_current_platform(self):
        global current_platform
        return current_platform
    
    def add_to_compare(self, title, price, url):
        global compare_list
        item = {
            'platform': current_platform,
            'title': title or '未知商品',
            'price': price or '未知价格',
            'url': url,
            'time': json.dumps({'__type__': 'datetime', 'value': ''})  # 简化
        }
        # 去重：同URL不重复添加
        for existing in compare_list:
            if existing['url'] == url:
                return "已在对比列表中"
        compare_list.append(item)
        self._save_compare_list()
        self._update_compare_badge()
        return f"已加入对比: {title[:20]}..."
    
    def remove_from_compare(self, index):
        global compare_list
        if 0 <= index < len(compare_list):
            removed = compare_list.pop(index)
            self._save_compare_list()
            self._update_compare_badge()
            return f"已移除: {removed['title'][:20]}..."
        return "索引无效"
    
    def get_compare_list(self):
        return compare_list
    
    def clear_compare(self):
        global compare_list
        compare_list = []
        self._save_compare_list()
        self._update_compare_badge()
        return "已清空对比列表"
    
    def toggle_compare_panel(self):
        global window
        if window:
            try:
                window.evaluate_js("""
                    (function() {
                        var panel = document.getElementById('ec-compare-panel');
                        if (panel) {
                            panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
                            return;
                        }
                        // 创建对比面板
                        panel = document.createElement('div');
                        panel.id = 'ec-compare-panel';
                        panel.style.cssText = 'position:fixed; right:0; top:50px; width:380px; bottom:0; background:#1a1a2e; color:white; z-index:999998; overflow-y:auto; padding:16px; font-family:sans-serif; box-shadow:-4px 0 20px rgba(0,0,0,0.5);';
                        panel.innerHTML = '<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px;"><h3 style="margin:0; color:#00d4ff;">📊 商品对比</h3><button id="ec-compare-close" style="background:none; border:none; color:white; font-size:20px; cursor:pointer;">×</button></div><div id="ec-compare-content">加载中...</div>';
                        document.body.appendChild(panel);
                        
                        document.getElementById('ec-compare-close').onclick = function() {
                            panel.style.display = 'none';
                        };
                        
                        // 加载对比数据
                        if (window.pywebview && window.pywebview.api) {
                            window.pywebview.api.get_compare_list().then(function(items) {
                                var content = document.getElementById('ec-compare-content');
                                if (!items || items.length === 0) {
                                    content.innerHTML = '<div style="text-align:center; color:#888; padding:40px 0;">暂无对比商品<br><br>在商品详情页点击"加入对比"按钮</div>';
                                    return;
                                }
                                var html = '<div style="margin-bottom:12px;"><button id="ec-compare-clear" style="background:#ff4444; border:none; color:white; padding:6px 12px; border-radius:4px; cursor:pointer; font-size:12px;">清空列表</button></div>';
                                var colors = {'taobao':'#ff5000','jd':'#e4393c','pdd':'#e02e24','douyin':'#888','tmall':'#ff0036'};
                                items.forEach(function(item, idx) {
                                    var color = colors[item.platform] || '#888';
                                    var platformName = {'taobao':'淘宝','jd':'京东','pdd':'拼多多','douyin':'抖音','tmall':'天猫'}[item.platform] || item.platform;
                                    html += '<div style="background:rgba(255,255,255,0.05); border-radius:8px; padding:12px; margin-bottom:10px; border-left:3px solid ' + color + ';">';
                                    html += '<div style="display:flex; justify-content:space-between; align-items:start;">';
                                    html += '<span style="background:' + color + '; color:white; padding:2px 8px; border-radius:4px; font-size:11px;">' + platformName + '</span>';
                                    html += '<button onclick="window.__ec_removeCompare(' + idx + ')" style="background:none; border:none; color:#ff4444; cursor:pointer; font-size:16px;">×</button>';
                                    html += '</div>';
                                    html += '<div style="margin-top:8px; font-size:13px; line-height:1.4;">' + (item.title || '未知商品') + '</div>';
                                    html += '<div style="margin-top:6px; color:#ff6b6b; font-size:16px; font-weight:bold;">¥' + (item.price || '???') + '</div>';
                                    html += '<button onclick="window.__ec_gotoCompare(' + idx + ')" style="margin-top:8px; background:rgba(0,212,255,0.2); border:1px solid rgba(0,212,255,0.3); color:#00d4ff; padding:4px 12px; border-radius:4px; cursor:pointer; font-size:12px;">查看商品</button>';
                                    html += '</div>';
                                });
                                content.innerHTML = html;
                                
                                document.getElementById('ec-compare-clear').onclick = function() {
                                    if (window.pywebview && window.pywebview.api) {
                                        window.pywebview.api.clear_compare();
                                    }
                                    content.innerHTML = '<div style="text-align:center; color:#888; padding:40px 0;">暂无对比商品</div>';
                                };
                            });
                        }
                    })();
                """)
            except Exception as e:
                print(f"切换对比面板失败: {e}")
        return "切换对比面板"
    
    def _save_compare_list(self):
        global compare_list
        try:
            data_file = os.path.join(get_script_dir(), 'compare.json')
            with open(data_file, 'w', encoding='utf-8') as f:
                json.dump(compare_list, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"保存对比列表失败: {e}")
    
    def _update_compare_badge(self):
        global window, compare_list
        if window:
            try:
                count = len(compare_list)
                window.evaluate_js(f"""
                    (function() {{
                        var badge = document.getElementById('ec-compare-badge');
                        if (!badge) {{
                            badge = document.createElement('span');
                            badge.id = 'ec-compare-badge';
                            badge.style.cssText = 'position:absolute; top:-4px; right:-4px; background:#ff4444; color:white; border-radius:50%; width:16px; height:16px; font-size:10px; display:flex; align-items:center; justify-content:center;';
                            var btn = document.querySelector('button[onclick*="toggle_compare_panel"]');
                            if (btn) {{ btn.style.position='relative'; btn.appendChild(badge); }}
                        }}
                        badge.textContent = '{count}';
                        badge.style.display = {count} > 0 ? 'flex' : 'none';
                    }})();
                """)
            except Exception as e:
                print(f"更新对比徽章失败: {e}")


# ============ 窗口回调 ============

def load_compare_list():
    global compare_list
    try:
        data_file = os.path.join(get_script_dir(), 'compare.json')
        if os.path.exists(data_file):
            with open(data_file, 'r', encoding='utf-8') as f:
                compare_list = json.load(f)
    except Exception as e:
        print(f"加载对比列表失败: {e}")
        compare_list = []


def inject_js():
    global window
    if not window:
        return
    
    try:
        scripts = [LINK_INTERCEPT_JS, CLEANUP_JS, SPA_ROUTER_JS]
        for script in scripts:
            try:
                window.evaluate_js(script)
            except Exception as e:
                print(f"基础脚本注入失败: {e}")
        
        # 延迟注入对比按钮，确保页面已加载
        def inject_compare_button():
            try:
                window.evaluate_js(COMPARE_BUTTON_JS)
                print("对比按钮注入成功")
            except Exception as e:
                print(f"对比按钮注入失败: {e}")
        
        # 延迟注入工具栏
        def inject_toolbar():
            try:
                window.evaluate_js(INJECT_TOOLBAR_JS)
                window.evaluate_js(HOTKEY_JS)
                print("工具栏注入成功")
                # 更新对比徽章
                api = API()
                api._update_compare_badge()
            except Exception as e:
                print(f"工具栏注入失败: {e}")
                threading.Timer(3.0, inject_toolbar).start()
        
        # 分阶段注入：先基础脚本，再对比按钮，最后工具栏
        threading.Timer(0.5, inject_compare_button).start()
        threading.Timer(1.0, inject_toolbar).start()
        threading.Timer(3.0, inject_toolbar).start()
        
    except Exception as e:
        print(f"JS注入失败: {e}")


def on_loaded():
    print("页面加载完成，注入脚本")
    inject_js()


def on_shown():
    print("窗口已显示")


def on_closing():
    settings = load_settings()
    if window:
        try:
            settings['width'] = window.width
            settings['height'] = window.height
            settings['x'] = window.x
            settings['y'] = window.y
            settings['last_platform'] = current_platform
        except:
            pass
    save_settings(settings)
    print("窗口关闭，设置已保存")


# ============ 主程序 ============

def create_window():
    global window
    
    settings = load_settings()
    width = settings.get('width', APP_WIDTH)
    height = settings.get('height', APP_HEIGHT)
    x = settings.get('x', None)
    y = settings.get('y', None)
    last_platform = settings.get('last_platform', DEFAULT_PLATFORM)
    
    global current_platform
    current_platform = last_platform if last_platform in PLATFORMS else DEFAULT_PLATFORM
    
    platform = PLATFORMS[current_platform]
    api = API()
    
    window = webview.create_window(
        title=f"{APP_TITLE} - {platform['name']}",
        url=platform['url'],
        width=width,
        height=height,
        x=x,
        y=y,
        min_size=(900, 600),
        confirm_close=False,
        js_api=api,
    )
    
    window.events.loaded += on_loaded
    window.events.shown += on_shown
    window.events.closing += on_closing
    
    user_data_dir = get_user_data_dir()
    
    webview.start(
        debug=False,
        http_server=False,
        gui='edgechromium',
        user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0',
        private_mode=False,
        storage_path=user_data_dir,
    )


def main():
    ensure_single_instance()
    load_compare_list()
    create_window()


if __name__ == '__main__':
    main()

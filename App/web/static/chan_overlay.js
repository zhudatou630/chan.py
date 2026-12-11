(() => {
  const FONT = '"Adwaita Sans", "Inter", "Sarasa UI SC", "Noto Sans CJK SC", sans-serif';

  function roundRectPath(ctx, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  }

  function createChanOverlay(getChart, getSeries, getContext) {
    let attachedSeries = null;
    let requestUpdate = null;

    function xForTime(timeVal) {
      const chart = getChart();
      const ctxData = getContext();
      if (!chart || timeVal === null || timeVal === undefined) return null;
      const ts = chart.timeScale();
      const direct = ts.timeToCoordinate(timeVal);
      if (direct !== null && Number.isFinite(direct)) return direct;
      const idx = ctxData.timeToIndex?.get(timeVal);
      if (idx !== undefined) {
        const c = ts.logicalToCoordinate(idx);
        if (c !== null && Number.isFinite(c)) return c;
      }
      return null;
    }

    function yForPrice(price) {
      const series = getSeries();
      if (!series || !Number.isFinite(price)) return null;
      const y = series.priceToCoordinate(price);
      return y !== null && Number.isFinite(y) ? y : null;
    }

    function renderAll(ctx, width, height) {
      const state = getContext();
      const data = state.chanData;
      const layers = state.layers;
      const p = state.palette;
      if (!data || !p) return;

      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 0, width, height);
      ctx.clip();

      // 1. 合并 K 线 (KLC) — optional, subtle outline
      if (layers.klc && Array.isArray(data.klc)) {
        ctx.save();
        ctx.lineWidth = 1;
        for (const klc of data.klc) {
          const x1 = xForTime(klc.beginTime);
          const x2 = xForTime(klc.endTime);
          const yTop = yForPrice(klc.high);
          const yBot = yForPrice(klc.low);
          if (x1 === null || x2 === null || yTop === null || yBot === null) continue;
          const left = Math.min(x1, x2) - 3;
          const right = Math.max(x1, x2) + 3;
          if (right < -20 || left > width + 20) continue;
          const top = Math.min(yTop, yBot);
          const h = Math.max(2, Math.abs(yBot - yTop));
          const isTop = klc.type === "TOP";
          const isBot = klc.type === "BOTTOM";
          ctx.strokeStyle = isTop
            ? p.klcTop
            : isBot
              ? p.klcBottom
              : p.klcNeutral;
          ctx.fillStyle = isTop
            ? p.klcTopFill
            : isBot
              ? p.klcBottomFill
              : "transparent";
          if (isTop || isBot) ctx.fillRect(left, top, right - left, h);
          ctx.strokeRect(left + 0.5, top + 0.5, Math.max(1, right - left - 1), Math.max(1, h - 1));
        }
        ctx.restore();
      }

      // 2. 中枢 (ZS) — translucent shaded zone with subtle price labels
      if (layers.zs && Array.isArray(data.zs)) {
        ctx.save();
        ctx.font = `500 10.5px ${FONT}`;
        ctx.textBaseline = "middle";
        for (const zs of data.zs) {
          if (zs.isOneBi) continue;
          const x1 = xForTime(zs.beginTime);
          const x2 = xForTime(zs.endTime);
          const yTop = yForPrice(zs.high);
          const yBot = yForPrice(zs.low);
          if (x1 === null || x2 === null || yTop === null || yBot === null) continue;
          const left = Math.min(x1, x2);
          const right = Math.max(x1, x2);
          if (right < -20 || left > width + 20) continue;
          const top = Math.min(yTop, yBot);
          const rectW = Math.max(4, right - left);
          const rectH = Math.max(2, Math.abs(yBot - yTop));

          ctx.fillStyle = zs.isSure ? p.zsFill : p.zsDraftFill;
          ctx.fillRect(left, top, rectW, rectH);

          ctx.strokeStyle = zs.isSure ? p.zsBorder : p.zsDraftBorder;
          ctx.lineWidth = 1.25;
          ctx.setLineDash(zs.isSure ? [] : [4, 3]);
          ctx.strokeRect(left + 0.5, top + 0.5, rectW - 1, rectH - 1);

          // Show subtle high/low edge prices when box is wide enough
          if (rectW >= 54 && rectH >= 18) {
            ctx.setLineDash([]);
            ctx.fillStyle = p.zsText;
            ctx.textAlign = "right";
            const tx = Math.min(right - 4, width - 6);
            if (tx > left + 28) {
              ctx.fillText(zs.high.toFixed(2), tx, top + 9);
              ctx.fillText(zs.low.toFixed(2), tx, top + rectH - 8);
            }
          }
        }
        ctx.restore();
      }

      // 3. 笔 (Bi) — clean crisp stroke
      if (layers.bi && Array.isArray(data.bi)) {
        ctx.save();
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        for (const bi of data.bi) {
          const x1 = xForTime(bi.beginTime);
          const y1 = yForPrice(bi.beginVal);
          const x2 = xForTime(bi.endTime);
          const y2 = yForPrice(bi.endVal);
          if (x1 === null || y1 === null || x2 === null || y2 === null) continue;
          if (Math.max(x1, x2) < -20 || Math.min(x1, x2) > width + 20) continue;
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.strokeStyle = bi.isSure ? p.biColor : p.biDraftColor;
          ctx.lineWidth = bi.isSure ? 1.45 : 1.25;
          ctx.setLineDash(bi.isSure ? [] : [4, 3]);
          ctx.stroke();
        }
        ctx.restore();
      }

      // 4. 线段 (Seg) — refined distinct accent stroke + subtle pivot dots
      if (layers.seg && Array.isArray(data.seg)) {
        ctx.save();
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        for (const seg of data.seg) {
          const x1 = xForTime(seg.beginTime);
          const y1 = yForPrice(seg.beginVal);
          const x2 = xForTime(seg.endTime);
          const y2 = yForPrice(seg.endVal);
          if (x1 === null || y1 === null || x2 === null || y2 === null) continue;
          if (Math.max(x1, x2) < -20 || Math.min(x1, x2) > width + 20) continue;
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.strokeStyle = seg.isSure ? p.segColor : p.segDraftColor;
          ctx.lineWidth = seg.isSure ? 2.25 : 1.9;
          ctx.setLineDash(seg.isSure ? [] : [6, 4]);
          ctx.stroke();

          ctx.setLineDash([]);
          ctx.fillStyle = seg.isSure ? p.segColor : p.segDraftColor;
          ctx.beginPath();
          ctx.arc(x2, y2, 2.6, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // 5. 买卖点 (BSP & optional SegBSP) — pill badges with pointer & basic collision avoidance
      const points = [];
      if (layers.bsp && Array.isArray(data.bsp)) {
        for (const item of data.bsp) points.push(item);
      }
      if (layers.segBsp && Array.isArray(data.segBsp)) {
        for (const item of data.segBsp) points.push(item);
      }

      if (points.length > 0) {
        ctx.save();
        ctx.font = `600 11px ${FONT}`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";

        const placedBuy = [];
        const placedSell = [];

        for (const bsp of points) {
          const x = xForTime(bsp.time);
          const y = yForPrice(bsp.price);
          if (x === null || y === null) continue;
          if (x < 14 || x > width - 14) continue;

          const label = bsp.desc || (bsp.isBuy ? `b${bsp.type}` : `s${bsp.type}`);
          const textW = ctx.measureText(label).width;
          const padX = 6;
          const pillW = Math.max(24, Math.ceil(textW + padX * 2));
          const pillH = 18;
          const arrowGap = 6;
          const bg = bsp.isBuy ? p.bspBuyBg : p.bspSellBg;
          const fg = bsp.isBuy ? p.bspBuyFg : p.bspSellFg;
          const border = bsp.isBuy ? p.bspBuyBorder : p.bspSellBorder;

          let cy;
          if (bsp.isBuy) {
            cy = y + arrowGap + pillH / 2 + 4;
            // Avoid overlapping previous nearby buy pills
            for (const prev of placedBuy) {
              if (Math.abs(prev.x - x) < (prev.w + pillW) / 2 + 4 && Math.abs(prev.y - cy) < pillH + 3) {
                cy = prev.y + pillH + 3;
              }
            }
            cy = Math.min(height - pillH / 2 - 4, cy);
            placedBuy.push({ x, y: cy, w: pillW });
          } else {
            cy = y - arrowGap - pillH / 2 - 4;
            for (const prev of placedSell) {
              if (Math.abs(prev.x - x) < (prev.w + pillW) / 2 + 4 && Math.abs(prev.y - cy) < pillH + 3) {
                cy = prev.y - pillH - 3;
              }
            }
            cy = Math.max(pillH / 2 + 4, cy);
            placedSell.push({ x, y: cy, w: pillW });
          }

          const rx = Math.round(x - pillW / 2);
          const ry = Math.round(cy - pillH / 2);

          // Tiny connector stem
          ctx.strokeStyle = border;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          if (bsp.isBuy) {
            ctx.moveTo(x, y + 2);
            ctx.lineTo(x, ry);
          } else {
            ctx.moveTo(x, y - 2);
            ctx.lineTo(x, ry + pillH);
          }
          ctx.stroke();

          // Pill badge (solid black for Buy, crisp white with ink border for Sell)
          ctx.fillStyle = bg;
          roundRectPath(ctx, rx, ry, pillW, pillH, 4);
          ctx.fill();

          if (!bsp.isBuy || bsp.isSeg) {
            ctx.strokeStyle = border;
            ctx.lineWidth = bsp.isSeg ? 1.5 : 1.15;
            ctx.stroke();
          }

          ctx.fillStyle = fg;
          ctx.fillText(label, x, cy + 0.5);
        }
        ctx.restore();
      }

      ctx.restore();
    }

    const paneView = {
      zOrder() {
        return "top";
      },
      renderer() {
        return {
          draw(target) {
            target.useMediaCoordinateSpace(({ context, mediaSize }) => {
              renderAll(context, mediaSize.width, mediaSize.height);
            });
          },
        };
      },
    };

    const primitive = {
      attached(param) {
        requestUpdate = param.requestUpdate;
      },
      detached() {
        requestUpdate = null;
      },
      updateAllViews() {},
      paneViews() {
        return [paneView];
      },
    };

    return {
      attach(series) {
        if (attachedSeries && attachedSeries !== series) {
          try { attachedSeries.detachPrimitive(primitive); } catch {}
        }
        attachedSeries = series;
        if (series && typeof series.attachPrimitive === "function") {
          series.attachPrimitive(primitive);
        }
        this.redraw();
      },
      redraw() {
        if (requestUpdate) requestUpdate();
      },
    };
  }

  window.ChanOverlay = { create: createChanOverlay };
})();

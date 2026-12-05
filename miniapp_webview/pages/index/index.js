Page({
  data: { url: "https://geologicaldisaster.jtsjai.host/", loading: true, errored: false },
  onLoad(e) { this.setData({ loading: true, errored: false }); },
  onLoad() { this.setData({ loading: false }); },
  onError(e) { this.setData({ loading: false, errored: true }); },
  onRetry() { this.setData({ url: "https://geologicaldisaster.jtsjai.host/?t=" + Date.now(), loading: true, errored: false }); }
})

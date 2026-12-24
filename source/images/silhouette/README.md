# 把「剪影」照片放在这个目录

支持 `.jpg` / `.jpeg` / `.png` / `.webp` / `.gif` / `.bmp`，按文件名排序。

放好照片后，在 `E:\westbar` 下运行：

```powershell
.\bin\gallery.ps1 -Publish
```

脚本会自动：
1. 读取每张照片的尺寸，生成瀑布流数据 `source/_data/masonry.yml`
2. 更新「剪影」分类文章 `source/_posts/剪影.md`（含全部照片）
3. 构建并发布到 https://www.westbar.cn/gallery/ 和 /categories/剪影/

> 本 README 不会被当成照片，可保留。文件名建议用中文或简洁英文，如 `2026-12-黄昏.jpg`。

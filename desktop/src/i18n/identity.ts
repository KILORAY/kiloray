// Host display names and image status messages only. Keep addresses, IDs and user labels intact.
export default {
  '本机': ['本機', 'Local', 'このコンピュータ', '로컬', 'Local', 'Local'],
  '公网': ['公網', 'Internet', 'インターネット', '인터넷', 'Internet', 'Internet'],
  '公网主机': ['公網主機', 'Public host', '公開ホスト', '공개 호스트', 'Servidor público', 'Servidor público'],
  '主机指标暂不可用': ['主機指標暫時無法使用', 'Host metrics are temporarily unavailable.', 'ホストの指標を現在取得できません。', '현재 호스트 지표를 사용할 수 없습니다.', 'Las métricas del servidor no están disponibles en este momento.', 'As métricas do servidor estão indisponíveis no momento.'],
  '主机已变化，请刷新': ['主機已變更，請重新整理', 'The host has changed. Refresh the list.', 'ホストが変更されました。一覧を更新してください。', '호스트가 변경되었습니다. 목록을 새로고침하세요.', 'El servidor ha cambiado. Actualiza la lista.', 'O servidor mudou. Atualize a lista.'],

  '渲染配置 · 宿主机 GPU（{node}）': ['渲染配置 · 宿主機 GPU（{node}）', 'Rendering · Host GPU ({node})', '描画 · ホスト GPU（{node}）', '렌더링 · 호스트 GPU({node})', 'Renderizado · GPU del host ({node})', 'Renderização · GPU do host ({node})'],
  '此镜像无法核验 ARM64 转译': ['無法核驗此映像的 ARM64 轉譯', 'Cannot verify ARM64 translation for this image.', 'このイメージの ARM64 変換を確認できません。', '이 이미지의 ARM64 변환을 검증할 수 없습니다.', 'No se puede verificar la traducción ARM64 de esta imagen.', 'Não é possível verificar a tradução ARM64 desta imagem.'],
  '转译核验失败': ['轉譯核驗失敗', 'Translation check failed.', '変換の確認に失敗しました。', '변환 검증에 실패했습니다.', 'Error al verificar la traducción.', 'Falha ao verificar a tradução.'],
  '镜像已变更，请刷新后重试': ['映像已變更，請重新整理後再試', 'The image changed. Refresh and try again.', 'イメージが変更されました。更新して再試行してください。', '이미지가 변경되었습니다. 새로고침 후 다시 시도하세요.', 'La imagen ha cambiado. Actualiza la lista y vuelve a intentarlo.', 'A imagem mudou. Atualize e tente de novo.'],
  '未确认 ARM64 转译结果': ['尚未確認 ARM64 轉譯結果', 'ARM64 translation result unconfirmed.', 'ARM64 変換の結果は未確認です。', 'ARM64 변환 결과가 확인되지 않았습니다.', 'Resultado de la traducción ARM64 sin confirmar.', 'Resultado da tradução ARM64 não confirmado.'],
  '无法获取在线镜像': ['無法取得線上映像', 'Could not load online images.', 'オンラインイメージを取得できません。', '온라인 이미지를 가져올 수 없습니다.', 'No se pudieron obtener las imágenes en línea.', 'Não foi possível carregar as imagens online.'],
  '镜像版本或引用无效': ['映像版本或參照無效', 'Invalid image version or reference.', 'イメージのバージョンまたは参照先が無効です。', '이미지 버전 또는 참조가 올바르지 않습니다.', 'Versión o referencia de imagen no válida.', 'Versão ou referência da imagem inválida.'],
  '下载镜像失败': ['映像下載失敗', 'Image download failed.', 'イメージをダウンロードできません。', '이미지 다운로드에 실패했습니다.', 'Error al descargar la imagen.', 'Falha ao baixar a imagem.'],
  '无法确认下载结果，请核对镜像列表': ['無法確認下載結果，請核對映像清單', 'Download unconfirmed. Check the image list.', 'ダウンロード結果が不明です。イメージ一覧を確認してください。', '다운로드 결과를 확인할 수 없습니다. 이미지 목록을 확인하세요.', 'Descarga sin confirmar. Revisa la lista de imágenes.', 'Download não confirmado. Confira a lista de imagens.'],
  '主机未确认清理结果': ['主機尚未確認清理結果', 'The host did not confirm cleanup.', 'ホストからクリーンアップの確認がありませんでした。', '호스트가 정리 결과를 확인하지 않았습니다.', 'El servidor no confirmó la limpieza.', 'O servidor não confirmou a limpeza.'],

  '无法确认核验结果': ['無法確認核驗結果', 'Could not confirm the verification result.', '検証結果を確認できません。', '검증 결과를 확인할 수 없습니다.', 'No se pudo confirmar el resultado de la verificación.', 'Não foi possível confirmar o resultado da verificação.'],
  '主机未提供镜像引用': ['主機未提供映像參照', 'The host did not provide an image reference.', 'ホストがイメージの参照先を返しませんでした。', '호스트가 이미지 참조를 제공하지 않았습니다.', 'El servidor no proporcionó una referencia de imagen.', 'O servidor não forneceu a referência da imagem.'],
  '镜像已不可用或主机不支持 GMS 核验': ['映像已無法使用或主機不支援 GMS 核驗', 'The image is unavailable or the host does not support GMS checks.', 'イメージが利用できないか、ホストが GMS の確認に対応していません。', '이미지를 사용할 수 없거나 호스트가 GMS 검증을 지원하지 않습니다.', 'La imagen no está disponible o el servidor no admite la verificación de GMS.', 'A imagem está indisponível ou o servidor não suporta a verificação do GMS.'],
  '主机不支持镜像 GMS 核验': ['主機不支援映像 GMS 核驗', 'This host cannot check images for GMS.', 'このホストはイメージの GMS 確認に対応していません。', '호스트에서 이미지의 GMS 검증을 지원하지 않습니다.', 'Este servidor no permite verificar GMS en las imágenes.', 'Este servidor não permite verificar o GMS nas imagens.'],
  '无法核验 GMS': ['無法核驗 GMS', 'Could not verify GMS.', 'GMS を確認できません。', 'GMS를 검증할 수 없습니다.', 'No se pudo verificar GMS.', 'Não foi possível verificar o GMS.'],
  '主机未返回完整的 GMS 核验结果': ['主機未傳回完整的 GMS 核驗結果', 'The host returned incomplete GMS results.', 'ホストが返した GMS の検証結果が不完全です。', '호스트의 GMS 검증 결과가 불완전합니다.', 'El servidor devolvió resultados incompletos de GMS.', 'O servidor retornou resultados incompletos do GMS.'],
  '镜像已变更，请刷新列表': ['映像已變更，請重新整理清單', 'The image changed. Refresh the list.', 'イメージが変更されました。一覧を更新してください。', '이미지가 변경되었습니다. 목록을 새로고침하세요.', 'La imagen ha cambiado. Actualiza la lista.', 'A imagem mudou. Atualize a lista.'],
  '无法读取云机 GMS 状态': ['無法讀取雲端手機的 GMS 狀態', 'Could not read GMS status on the cloud phone.', 'クラウド端末の GMS 状態を取得できません。', '클라우드폰의 GMS 상태를 읽을 수 없습니다.', 'No se pudo leer el estado de GMS del teléfono.', 'Não foi possível ler o status do GMS no celular.'],
  '主机未返回完整的云机 GMS 状态': ['主機未傳回完整的雲端手機 GMS 狀態', 'The host returned incomplete GMS status for this cloud phone.', 'ホストが返したクラウド端末の GMS 状態が不完全です。', '호스트가 반환한 클라우드폰 GMS 상태가 불완전합니다.', 'El servidor devolvió un estado de GMS incompleto para este teléfono.', 'O servidor retornou um status de GMS incompleto para este celular.'],
  '无法读取 Google 组件状态': ['無法讀取 Google 元件狀態', 'Could not read Google component status.', 'Google コンポーネントの状態を取得できません。', 'Google 구성 요소 상태를 읽을 수 없습니다.', 'No se pudo leer el estado de los componentes de Google.', 'Não foi possível ler o status dos componentes do Google.'],
  '未检测到': ['未偵測到', 'Not detected', '未検出', '감지되지 않음', 'No detectado', 'Não detectado']
}

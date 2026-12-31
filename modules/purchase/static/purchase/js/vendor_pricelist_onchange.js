(() => {
  const forms = [...document.querySelectorAll(
    'form[data-dev-entity="vendor-pricelist-items"], form[data-dev-entity="vendor-pricelist-tiers"]',
  )];
  if (!forms.length) return;
  const endpoint = '/api/purchase/vendor-pricelist-onchange/';
  const value = (form, name) => form.querySelector(`#id_${name}`)?.value || '';
  const setIfBlank = (form, name, nextValue) => {
    const input = form.querySelector(`#id_${name}`);
    if (input && !input.value && nextValue !== undefined && nextValue !== null) {
      input.value = String(nextValue);
    }
  };
  const setValue = (form, name, nextValue) => {
    const input = form.querySelector(`#id_${name}`);
    if (input && nextValue !== undefined && nextValue !== null) input.value = String(nextValue);
  };
  const request = async (form, params) => {
    params.set('entity', form.dataset.devEntity || '');
    const response = await fetch(`${endpoint}?${params.toString()}`, {headers: {Accept: 'application/json'}});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'Unable to apply vendor pricelist defaults.');
    return payload;
  };

  forms.forEach((form) => {
    const entity = form.dataset.devEntity;
    const applyItem = (payload) => {
      const item = payload.item || {};
      setIfBlank(form, 'uom', item.uom);
      setIfBlank(form, 'vendor_uom', item.uom);
      setIfBlank(form, 'vendor_product_name', item.vendor_product_name || payload.product?.name);
      setIfBlank(form, 'unit_price', item.unit_price || payload.product?.purchase_price);
      setIfBlank(form, 'lead_time_days', item.lead_time_days);
    };
    const applyTier = (payload) => {
      const tier = payload.tier || {};
      setIfBlank(form, 'minimum_quantity', tier.minimum_quantity);
      setIfBlank(form, 'maximum_quantity', tier.maximum_quantity);
      setIfBlank(form, 'tier_price', tier.tier_price);
      setIfBlank(form, 'free_uom', tier.free_uom);
    };

    if (entity === 'vendor-pricelist-items') {
      const reload = async () => {
        const pricelistId = value(form, 'pricelist');
        const productId = value(form, 'product');
        if (!pricelistId || !productId) return;
        try {
          applyItem(await request(form, new URLSearchParams({pricelist_id: pricelistId, product_id: productId})));
        } catch (error) { window.alert(error.message); }
      };
      form.querySelector('#id_pricelist')?.addEventListener('change', reload);
      form.querySelector('#id_product')?.addEventListener('change', reload);
    } else {
      const reload = async () => {
        const itemId = value(form, 'item');
        if (!itemId) return;
        try {
          applyTier(await request(form, new URLSearchParams({item_id: itemId})));
        } catch (error) { window.alert(error.message); }
      };
      form.querySelector('#id_item')?.addEventListener('change', reload);
    }
  });
})();

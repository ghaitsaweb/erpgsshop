(() => {
  const forms = [...document.querySelectorAll(
    'form[data-dev-entity="purchase-requests"], form[data-dev-entity="purchase-quotations"], form[data-dev-entity="purchases"], form[data-dev-entity="blanket-orders"]',
  )];
  if (!forms.length) return;
  const endpoint = '/api/purchase/onchange/';
  const field = (row, suffix) => row?.querySelector(`[name$="-${suffix}"]`);
  const rowsFor = (form) => [...form.querySelectorAll('.document-line-row')]
    .filter((row) => !row.hidden && !field(row, 'DELETE')?.checked);
  const setIfBlank = (input, value) => {
    if (input && !input.value && value !== undefined && value !== null) input.value = value;
  };
  const header = (form, name) => form.querySelector(`#id_${name}`)?.value || '';

  const applyHeaderDefaults = (form, row) => {
    const entity = form.dataset.devEntity;
    const warehouse = header(form, entity === 'purchase-requests' ? 'destination_warehouse' : 'warehouse');
    if (entity === 'purchase-requests') setIfBlank(field(row, 'destination_warehouse'), warehouse);
    else setIfBlank(field(row, 'warehouse'), warehouse);
    setIfBlank(field(row, 'expiry_date'), header(form, 'expiry_date'));
    setIfBlank(field(row, 'expected_date'), header(form, entity === 'purchase-requests' ? 'required_date' : 'expected_date'));
  };
  const request = async (form, params) => {
    params.set('entity', form.dataset.devEntity || '');
    params.set('company_id', header(form, 'company'));
    const response = await fetch(`${endpoint}?${params.toString()}`, {headers: {Accept: 'application/json'}});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'Unable to apply Purchase defaults.');
    return payload;
  };

  forms.forEach((form) => {
    const body = form.querySelector('[data-document-line-body]');
    if (!body) return;
    const template = form.querySelector('#id_order_template');
    const orderType = form.querySelector('#id_order_type');
    const vendor = form.querySelector('#id_vendor');
    const lineAdd = form.querySelector('[data-add-document-line]');
    const activeRows = () => rowsFor(form);
    const clearRows = () => activeRows().forEach((row) => row.querySelector('.line-remove')?.click());
    const addTemplateRow = (values) => {
      lineAdd?.click();
      const row = body.lastElementChild;
      if (!row) return;
      const product = field(row, 'product');
      if (product) product.value = values.product_id || '';
      setIfBlank(field(row, 'description'), values.description);
      setIfBlank(field(row, 'quantity'), values.quantity || values.agreed_quantity);
      setIfBlank(field(row, 'agreed_quantity'), values.agreed_quantity || values.quantity);
      setIfBlank(field(row, 'unit_price'), values.unit_price || values.target_unit_price);
      setIfBlank(field(row, 'target_unit_price'), values.target_unit_price || values.unit_price);
      applyHeaderDefaults(form, row);
    };
    template?.addEventListener('change', async () => {
      if (!template.value) return;
      try {
        const payload = await request(form, new URLSearchParams({order_template_id: template.value}));
        if (payload.order_type_id && orderType) orderType.value = String(payload.order_type_id);
        if (payload.vendor_id && vendor) vendor.value = String(payload.vendor_id);
        if (payload.lines?.length && lineAdd) {
          clearRows();
          payload.lines.forEach(addTemplateRow);
        }
      } catch (error) { window.alert(error.message); }
    });
    body.addEventListener('change', async (event) => {
      const input = event.target;
      const row = input.closest('.document-line-row');
      if (!row) return;
      if (input.matches('[name$="-product"]') && input.value) {
        try {
          const payload = await request(form, new URLSearchParams({product_id: input.value}));
          const product = payload.product || {};
          setIfBlank(field(row, 'description'), product.description);
          setIfBlank(field(row, 'unit_price'), product.unit_price);
          setIfBlank(field(row, 'target_unit_price'), product.target_unit_price);
          applyHeaderDefaults(form, row);
        } catch (error) { window.alert(error.message); }
      }
      if (input.matches('[name$="-warehouse"], [name$="-destination_warehouse"]')) {
        const headerName = form.dataset.devEntity === 'purchase-requests' ? 'destination_warehouse' : 'warehouse';
        const headerInput = form.querySelector(`#id_${headerName}`);
        if (headerInput && !headerInput.value) headerInput.value = input.value;
      }
    });
    ['warehouse', 'destination_warehouse', 'expected_date', 'required_date', 'expiry_date'].forEach((name) => {
      form.querySelector(`#id_${name}`)?.addEventListener('change', () => activeRows().forEach((row) => applyHeaderDefaults(form, row)));
    });
    activeRows().forEach((row) => applyHeaderDefaults(form, row));
  });
})();

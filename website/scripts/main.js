(() => {
  const sections = document.querySelectorAll('.reveal');
  const io = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('show');
        io.unobserve(entry.target);
      }
    });
  }, { threshold: 0.18 });
  sections.forEach((el) => io.observe(el));

  const form = document.getElementById('leadForm');
  const msg = document.getElementById('formMessage');
  if (form && msg) {
    form.addEventListener('submit', (e) => {
      if (!form.checkValidity()) {
        e.preventDefault();
        msg.textContent = 'Please complete all fields.';
        msg.style.color = '#ff7a8a';
        return;
      }
      const submitBtn = form.querySelector('button[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;
      msg.textContent = 'Submitting...';
      msg.style.color = '#64c7ff';
    });
  }

  const y = document.getElementById('year');
  if (y) y.textContent = String(new Date().getFullYear());
})();

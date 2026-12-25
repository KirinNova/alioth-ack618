// SPDX-License-Identifier: GPL-2.0-only
/*
 * FPC1020 / FPC1540 side fingerprint sensor driver for Redmi K40 (alioth)
 * on ACK 6.18.
 *
 * Acquires shared TLMM IRQ/RST GPIOs lazily when userspace writes 1 to
 * compatible_all or device_prepare, allowing Goodix and FPC1540 side
 * fingerprint hardware variants on alioth to coexist without boot-time
 * GPIO contention.
 */

#include <linux/delay.h>
#include <linux/device.h>
#include <linux/gpio/consumer.h>
#include <linux/interrupt.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_qos.h>
#include <linux/pm_wakeup.h>
#include <linux/regulator/consumer.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>

struct fpc1020_dev {
	struct device *dev;
	struct regulator *vdd;
	bool vdd_enabled;
	struct gpio_desc *rst_gpio;
	struct gpio_desc *irq_gpio;
	int irq;
	bool hw_acquired;
	bool irq_enabled;
	bool wakeup_enabled;
	bool fingerdown_wait;
	struct mutex lock;
	struct pm_qos_request latency_qos;
	struct work_struct qos_boost_work;
	struct delayed_work qos_release_work;
};

static void fpc1020_qos_release_work(struct work_struct *work)
{
	struct fpc1020_dev *fpc = container_of(to_delayed_work(work),
					       struct fpc1020_dev,
					       qos_release_work);

	cpu_latency_qos_update_request(&fpc->latency_qos, PM_QOS_DEFAULT_VALUE);
}

static void fpc1020_boost_latency(struct fpc1020_dev *fpc, unsigned int ms)
{
	cpu_latency_qos_update_request(&fpc->latency_qos, 0);
	mod_delayed_work(system_highpri_wq, &fpc->qos_release_work,
			 msecs_to_jiffies(ms));
}

static void fpc1020_qos_boost_work(struct work_struct *work)
{
	struct fpc1020_dev *fpc = container_of(work, struct fpc1020_dev,
					       qos_boost_work);

	fpc1020_boost_latency(fpc, 500);
}

static irqreturn_t fpc1020_irq_handler(int irq, void *data)
{
	struct fpc1020_dev *fpc = data;

	pm_wakeup_event(fpc->dev, 1000);
	sysfs_notify(&fpc->dev->kobj, NULL, "irq");
	queue_work(system_highpri_wq, &fpc->qos_boost_work);
	return IRQ_HANDLED;
}

static int fpc1020_hw_reset_locked(struct fpc1020_dev *fpc)
{
	if (!fpc->rst_gpio)
		return -ENODEV;

	/* Active-low reset pulse: assert >= 3ms, deassert and settle >= 1.25ms */
	gpiod_set_value_cansleep(fpc->rst_gpio, 1);
	usleep_range(3000, 3500);
	gpiod_set_value_cansleep(fpc->rst_gpio, 0);
	usleep_range(1250, 1500);
	return 0;
}

static void fpc1020_release_hw_locked(struct fpc1020_dev *fpc)
{
	if (!fpc->hw_acquired)
		return;

	if (fpc->irq > 0) {
		if (fpc->wakeup_enabled) {
			disable_irq_wake(fpc->irq);
			fpc->wakeup_enabled = false;
		}
		free_irq(fpc->irq, fpc);
		fpc->irq = -1;
		fpc->irq_enabled = false;
	}
	if (fpc->irq_gpio) {
		gpiod_put(fpc->irq_gpio);
		fpc->irq_gpio = NULL;
	}
	if (fpc->rst_gpio) {
		gpiod_put(fpc->rst_gpio);
		fpc->rst_gpio = NULL;
	}
	if (fpc->vdd && fpc->vdd_enabled) {
		regulator_disable(fpc->vdd);
		fpc->vdd_enabled = false;
	}
	fpc->hw_acquired = false;
}

static int fpc1020_acquire_hw_locked(struct fpc1020_dev *fpc)
{
	int ret;

	if (fpc->hw_acquired)
		return 0;

	fpc->rst_gpio = gpiod_get_optional(fpc->dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(fpc->rst_gpio)) {
		ret = PTR_ERR(fpc->rst_gpio);
		fpc->rst_gpio = NULL;
		dev_warn(fpc->dev, "failed to acquire reset gpio: %d\n", ret);
		return ret;
	}

	fpc->irq_gpio = gpiod_get_optional(fpc->dev, "irq", GPIOD_IN);
	if (IS_ERR(fpc->irq_gpio)) {
		ret = PTR_ERR(fpc->irq_gpio);
		fpc->irq_gpio = NULL;
		dev_warn(fpc->dev, "failed to acquire irq gpio: %d\n", ret);
		goto err_put_rst;
	}

	if (fpc->vdd && !fpc->vdd_enabled) {
		ret = regulator_enable(fpc->vdd);
		if (ret)
			dev_warn(fpc->dev, "failed to enable vdd_io: %d\n", ret);
		else {
			fpc->vdd_enabled = true;
			usleep_range(10000, 11000);
		}
	}

	if (fpc->irq_gpio) {
		fpc->irq = gpiod_to_irq(fpc->irq_gpio);
		if (fpc->irq > 0) {
			ret = request_irq(fpc->irq, fpc1020_irq_handler,
					  IRQF_TRIGGER_RISING | IRQF_ONESHOT,
					  "fpc1020_fp", fpc);
			if (ret) {
				dev_warn(fpc->dev, "request_irq(%d) failed: %d\n",
					 fpc->irq, ret);
				fpc->irq = -1;
				goto err_put_irq;
			}
			fpc->irq_enabled = true;
			if (enable_irq_wake(fpc->irq) == 0)
				fpc->wakeup_enabled = true;
		}
	}

	fpc->hw_acquired = true;
	fpc1020_hw_reset_locked(fpc);
	dev_info(fpc->dev, "FPC1020/1540 hardware acquired (irq=%d)\n", fpc->irq);
	return 0;

err_put_irq:
	if (fpc->vdd && fpc->vdd_enabled) {
		regulator_disable(fpc->vdd);
		fpc->vdd_enabled = false;
	}
	if (fpc->irq_gpio) {
		gpiod_put(fpc->irq_gpio);
		fpc->irq_gpio = NULL;
	}
err_put_rst:
	if (fpc->rst_gpio) {
		gpiod_put(fpc->rst_gpio);
		fpc->rst_gpio = NULL;
	}
	return ret;
}

static ssize_t irq_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	int val = 0;

	mutex_lock(&fpc->lock);
	if (fpc->irq_gpio)
		val = gpiod_get_value_cansleep(fpc->irq_gpio);
	mutex_unlock(&fpc->lock);
	return sysfs_emit(buf, "%d\n", val);
}
static DEVICE_ATTR_RO(irq);

static ssize_t irq_enable_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", fpc->irq_enabled ? 1 : 0);
}

static ssize_t irq_enable_store(struct device *dev, struct device_attribute *attr,
				const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	mutex_lock(&fpc->lock);
	if (fpc->irq > 0) {
		if (val && !fpc->irq_enabled) {
			enable_irq(fpc->irq);
			fpc->irq_enabled = true;
		} else if (!val && fpc->irq_enabled) {
			disable_irq_nosync(fpc->irq);
			fpc->irq_enabled = false;
		}
	}
	mutex_unlock(&fpc->lock);
	return count;
}
static DEVICE_ATTR_RW(irq_enable);

static ssize_t wakeup_enable_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", fpc->wakeup_enabled ? 1 : 0);
}

static ssize_t wakeup_enable_store(struct device *dev, struct device_attribute *attr,
				   const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	mutex_lock(&fpc->lock);
	if (fpc->irq > 0) {
		if (val && !fpc->wakeup_enabled) {
			if (enable_irq_wake(fpc->irq) == 0)
				fpc->wakeup_enabled = true;
		} else if (!val && fpc->wakeup_enabled) {
			disable_irq_wake(fpc->irq);
			fpc->wakeup_enabled = false;
		}
	}
	mutex_unlock(&fpc->lock);
	return count;
}
static DEVICE_ATTR_RW(wakeup_enable);

static ssize_t hw_reset_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	int ret;

	mutex_lock(&fpc->lock);
	if (!fpc->hw_acquired) {
		ret = fpc1020_acquire_hw_locked(fpc);
		if (ret) {
			mutex_unlock(&fpc->lock);
			return ret;
		}
	} else {
		fpc1020_hw_reset_locked(fpc);
	}
	mutex_unlock(&fpc->lock);
	return count;
}
static DEVICE_ATTR_WO(hw_reset);

static ssize_t regulator_enable_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", fpc->vdd_enabled ? 1 : 0);
}

static ssize_t regulator_enable_store(struct device *dev, struct device_attribute *attr,
				      const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	mutex_lock(&fpc->lock);
	if (fpc->vdd) {
		if (val && !fpc->vdd_enabled) {
			if (regulator_enable(fpc->vdd) == 0) {
				fpc->vdd_enabled = true;
				usleep_range(10000, 11000);
			}
		} else if (!val && fpc->vdd_enabled) {
			regulator_disable(fpc->vdd);
			fpc->vdd_enabled = false;
		}
	}
	mutex_unlock(&fpc->lock);
	return count;
}
static DEVICE_ATTR_RW(regulator_enable);

static ssize_t compatible_all_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", fpc->hw_acquired ? 1 : 0);
}

static ssize_t compatible_all_store(struct device *dev, struct device_attribute *attr,
				    const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;
	int ret = 0;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	mutex_lock(&fpc->lock);
	if (val)
		ret = fpc1020_acquire_hw_locked(fpc);
	else
		fpc1020_release_hw_locked(fpc);
	mutex_unlock(&fpc->lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(compatible_all);

static ssize_t device_prepare_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%s\n", fpc->hw_acquired ? "enable" : "disable");
}

static ssize_t device_prepare_store(struct device *dev, struct device_attribute *attr,
				    const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	int ret = 0;

	mutex_lock(&fpc->lock);
	if (sysfs_streq(buf, "enable") || sysfs_streq(buf, "1"))
		ret = fpc1020_acquire_hw_locked(fpc);
	else if (sysfs_streq(buf, "disable") || sysfs_streq(buf, "0"))
		fpc1020_release_hw_locked(fpc);
	else
		ret = -EINVAL;
	mutex_unlock(&fpc->lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(device_prepare);

static ssize_t fingerdown_wait_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", fpc->fingerdown_wait ? 1 : 0);
}

static ssize_t fingerdown_wait_store(struct device *dev, struct device_attribute *attr,
				     const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	fpc->fingerdown_wait = !!val;
	return count;
}
static DEVICE_ATTR_RW(fingerdown_wait);

static ssize_t clk_enable_store(struct device *dev, struct device_attribute *attr,
				const char *buf, size_t count)
{
	struct fpc1020_dev *fpc = dev_get_drvdata(dev);
	unsigned int val;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	if (val)
		fpc1020_boost_latency(fpc, 500);
	return count;
}
static DEVICE_ATTR_WO(clk_enable);

static struct attribute *fpc1020_attrs[] = {
	&dev_attr_irq.attr,
	&dev_attr_irq_enable.attr,
	&dev_attr_wakeup_enable.attr,
	&dev_attr_hw_reset.attr,
	&dev_attr_regulator_enable.attr,
	&dev_attr_compatible_all.attr,
	&dev_attr_device_prepare.attr,
	&dev_attr_fingerdown_wait.attr,
	&dev_attr_clk_enable.attr,
	NULL,
};

static const struct attribute_group fpc1020_attr_group = {
	.attrs = fpc1020_attrs,
};

static int fpc1020_probe(struct platform_device *pdev)
{
	struct fpc1020_dev *fpc;
	int ret;

	fpc = devm_kzalloc(&pdev->dev, sizeof(*fpc), GFP_KERNEL);
	if (!fpc)
		return -ENOMEM;

	fpc->dev = &pdev->dev;
	fpc->irq = -1;
	mutex_init(&fpc->lock);
	INIT_WORK(&fpc->qos_boost_work, fpc1020_qos_boost_work);
	INIT_DELAYED_WORK(&fpc->qos_release_work, fpc1020_qos_release_work);

	fpc->vdd = devm_regulator_get_optional(&pdev->dev, "vdd_io");
	if (IS_ERR(fpc->vdd)) {
		ret = PTR_ERR(fpc->vdd);
		if (ret == -ENODEV)
			fpc->vdd = NULL;
		else
			return dev_err_probe(&pdev->dev, ret, "failed to get vdd_io\n");
	}

	cpu_latency_qos_add_request(&fpc->latency_qos, PM_QOS_DEFAULT_VALUE);
	device_init_wakeup(&pdev->dev, true);
	platform_set_drvdata(pdev, fpc);

	ret = sysfs_create_group(&pdev->dev.kobj, &fpc1020_attr_group);
	if (ret) {
		cpu_latency_qos_remove_request(&fpc->latency_qos);
		device_init_wakeup(&pdev->dev, false);
		return ret;
	}

	dev_info(&pdev->dev, "FPC1020/1540 side fingerprint sysfs ready (lazy GPIO)\n");
	return 0;
}

static void fpc1020_remove(struct platform_device *pdev)
{
	struct fpc1020_dev *fpc = platform_get_drvdata(pdev);

	sysfs_remove_group(&pdev->dev.kobj, &fpc1020_attr_group);
	mutex_lock(&fpc->lock);
	fpc1020_release_hw_locked(fpc);
	mutex_unlock(&fpc->lock);
	cancel_work_sync(&fpc->qos_boost_work);
	cancel_delayed_work_sync(&fpc->qos_release_work);
	cpu_latency_qos_remove_request(&fpc->latency_qos);
	device_init_wakeup(&pdev->dev, false);
}

static const struct of_device_id fpc1020_of_match[] = {
	{ .compatible = "fpc,fpc1020" },
	{ }
};
MODULE_DEVICE_TABLE(of, fpc1020_of_match);

static struct platform_driver fpc1020_driver = {
	.driver = {
		.name = "fpc1020",
		.of_match_table = fpc1020_of_match,
	},
	.probe = fpc1020_probe,
	.remove = fpc1020_remove,
};
module_platform_driver(fpc1020_driver);

MODULE_DESCRIPTION("FPC1020/1540 Side Fingerprint Driver for Redmi K40 (alioth)");
MODULE_LICENSE("GPL");

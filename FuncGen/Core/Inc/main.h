/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.h
  * @brief          : Header for main.c file.
  *                   This file contains the common defines of the application.
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */

/* Define to prevent recursive inclusion -------------------------------------*/
#ifndef __MAIN_H
#define __MAIN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Includes ------------------------------------------------------------------*/
#include "stm32g4xx_hal.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */

/* USER CODE END Includes */

/* Exported types ------------------------------------------------------------*/
/* USER CODE BEGIN ET */

/* USER CODE END ET */

/* Exported constants --------------------------------------------------------*/
/* USER CODE BEGIN EC */

/* USER CODE END EC */

/* Exported macro ------------------------------------------------------------*/
/* USER CODE BEGIN EM */

/* USER CODE END EM */

/* Exported functions prototypes ---------------------------------------------*/
void Error_Handler(void);

/* USER CODE BEGIN EFP */

/* USER CODE END EFP */

/* Private defines -----------------------------------------------------------*/
#define LA0_Pin GPIO_PIN_0
#define LA0_GPIO_Port GPIOC
#define LA1_Pin GPIO_PIN_1
#define LA1_GPIO_Port GPIOC
#define LA2_Pin GPIO_PIN_2
#define LA2_GPIO_Port GPIOC
#define LA3_Pin GPIO_PIN_3
#define LA3_GPIO_Port GPIOC
#define SCOPE_CH1_Pin GPIO_PIN_0
#define SCOPE_CH1_GPIO_Port GPIOA
#define SCOPE_CH2_Pin GPIO_PIN_1
#define SCOPE_CH2_GPIO_Port GPIOA
#define GEN_CH1_Pin GPIO_PIN_4
#define GEN_CH1_GPIO_Port GPIOA
#define LD2_Pin GPIO_PIN_5
#define LD2_GPIO_Port GPIOA
#define GEN_CH2_Pin GPIO_PIN_6
#define GEN_CH2_GPIO_Port GPIOA
#define LA4_Pin GPIO_PIN_4
#define LA4_GPIO_Port GPIOC
#define LA5_Pin GPIO_PIN_5
#define LA5_GPIO_Port GPIOC
#define CONTINUITY_Pin GPIO_PIN_0
#define CONTINUITY_GPIO_Port GPIOB
#define TEST_CS_Pin GPIO_PIN_10
#define TEST_CS_GPIO_Port GPIOB
#define LA6_Pin GPIO_PIN_6
#define LA6_GPIO_Port GPIOC
#define LA7_Pin GPIO_PIN_7
#define LA7_GPIO_Port GPIOC
#define TEST_UART_TX_Pin GPIO_PIN_9
#define TEST_UART_TX_GPIO_Port GPIOA
#define FREQ_IN_Pin GPIO_PIN_3
#define FREQ_IN_GPIO_Port GPIOB
#define TEST_SCK_Pin GPIO_PIN_4
#define TEST_SCK_GPIO_Port GPIOB
#define TEST_MOSI_Pin GPIO_PIN_5
#define TEST_MOSI_GPIO_Port GPIOB
#define TEST_MISO_Pin GPIO_PIN_6
#define TEST_MISO_GPIO_Port GPIOB
#define TEST_SCL_Pin GPIO_PIN_8
#define TEST_SCL_GPIO_Port GPIOB
#define TEST_SDA_Pin GPIO_PIN_9
#define TEST_SDA_GPIO_Port GPIOB

/* USER CODE BEGIN Private defines */

/* USER CODE END Private defines */

#ifdef __cplusplus
}
#endif

#endif /* __MAIN_H */
